"""Plan an offline file inventory against two catalog revisions, without any I/O."""

import hashlib
import re
import unicodedata
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from libsync.library import AUDIO

# A baseline is the last version a device successfully synced. Paths belong to
# the device, while the UUID is the permanent identity shared by all devices.


def _index(tracks):
    names = {}
    for uid, track in tracks.items():
        name = track["name"]
        if name in names:
            raise ValueError(f"Multiple tracks use {name}")
        names[name] = uid
    return names


def _validate(base, local, server):
    if base and not local:
        raise ValueError("Empty music folder. Check that the library is available.")
    before = _index(base)
    after = _index(server)
    normalized = set()
    for name in sorted(before.keys() | local.keys() | after.keys()):
        if (
            Path(name).name != name
            or len(name.encode()) > 255
            or any(ord(c) < 32 for c in name)
            or "\\" in name
            or Path(name).suffix.lower() not in AUDIO
        ):
            raise ValueError(f"Unsafe or unsupported filename: {name!r}")
        key = unicodedata.normalize("NFC", name.casefold())
        if key in normalized:
            raise ValueError(f"Ambiguous case or Unicode spelling: {name}")
        normalized.add(key)
        if name in before and name in after and before[name] != after[name]:
            raise ValueError(f"Track identity changed at {name}. Review the two files first.")
    digests = list(local.values())
    for tracks in (base, server):
        for track in tracks.values():
            digests.append(track["sha256"])
            if not isinstance(track["tags"], dict) or any(
                not isinstance(k, str) or not isinstance(v, str) for k, v in track["tags"].items()
            ):
                raise ValueError("Expected text tags")
    if any(not isinstance(d, str) or not re.fullmatch("[a-f0-9]{64}", d) for d in digests):
        raise ValueError("Invalid SHA-256 digest")
    return before, after


def _identify(base, local, server, patches):
    """Use paths first; only propose moves for unique unmatched file pairs."""
    before, after = _validate(base, local, server)
    if patches.keys() - base.keys():
        raise ValueError("Tag edit has no local baseline")
    missing = defaultdict(list)
    added = defaultdict(list)
    for name in before.keys() - local.keys():
        missing[base[before[name]]["sha256"]].append(before[name])
    for name in local.keys() - before.keys():
        added[local[name]].append(name)
    owners = dict(before)
    for digest in missing.keys() & added.keys():
        if len(missing[digest]) != 1 or len(added[digest]) != 1:
            raise ValueError(
                "Ambiguous rename. Restore the original names and rename one at a time."
            )
        (uid,) = missing[digest]
        (name,) = added[digest]
        if name in after and after[name] != uid:
            raise ValueError(f"Rename collides with another track at {name}")
        owners[name] = uid

    identified, new = {}, {}
    for name, digest in local.items():
        uid = owners.get(name, after.get(name))
        if uid is None:
            new[name] = {"name": name, "sha256": digest, "tags": {}}
            continue
        if uid in identified:
            raise ValueError(f"Local files compete for {server[uid]['name']}. Review names first.")
        tags = (base[uid] if uid in base else server[uid])["tags"].copy()
        for key, value in patches.get(uid, {}).items():
            if (
                not isinstance(key, str)
                or "\x00" in key
                or (value is not None and (not isinstance(value, str) or "\x00" in value))
            ):
                raise ValueError("Expected text tags or null to clear a field")
            if value is None:
                tags.pop(key, None)
            else:
                tags[key] = value
        identified[uid] = {"name": name, "sha256": digest, "tags": tags}
    if patches.keys() - identified.keys():
        raise ValueError("A locally edited track is missing. Restore the file before syncing.")
    return identified, new


def _merge(base, local, server, decisions, local_tags):
    left, additions = _identify(base, local, server, local_tags or {})
    items = []
    merged = {}

    def choose(uid, name, kind, detail, options, field="file"):
        # Stable across repeated previews, independent of dictionary ordering.
        item_id = hashlib.sha256(f"{uid}\0{field}".encode()).hexdigest()
        default = next(iter(options)) if len(options) == 1 else ""
        items.append(
            {
                "id": item_id,
                "name": name,
                "kind": kind,
                "detail": detail,
                "choices": [{"value": value, "label": label} for value, label in options.items()],
                "default": default,
            }
        )
        if decisions is None:
            return default or "local"  # Placeholder for preview only.
        value = decisions.get(item_id, default)
        if not isinstance(value, str) or value not in options:
            raise ValueError(f"Review required for {name}: {detail}")
        return value

    for name, track in sorted(additions.items()):
        choose(f"add:{name}", name, "upload", "New on this laptop", {"local": "Upload"})
        if decisions is not None:
            merged[str(uuid4())] = track

    for uid in sorted(base.keys() | server.keys()):
        old = base.get(uid)
        laptop = left.get(uid)
        remote = server.get(uid)
        if laptop == remote:
            if remote is not None:
                merged[uid] = remote
            continue
        if old is None and laptop is None:
            choose(uid, remote["name"], "download", "New on the server", {"server": "Download"})
            merged[uid] = remote
            continue
        if laptop is None or remote is None:
            survivor = laptop or remote
            changed = survivor != old
            missing = "server" if laptop else "laptop"
            note = f"Missing on the {missing}."
            if changed:
                note += f" The other copy changed since sync ({old['name']})."
            side = choose(
                uid,
                survivor["name"],
                "conflict" if changed else "delete",
                note,
                {
                    "local": "Restore to server" if laptop else "Remove from server",
                    "server": "Remove from laptop" if laptop else "Restore to laptop",
                },
            )
            kept = laptop if side == "local" else remote
            if kept is not None:
                merged[uid] = kept
            continue

        def field(key, original, a, b, track_id=uid, name=laptop["name"]):
            if a == b:
                return a
            conflict = original != a and original != b
            kind = "conflict" if conflict else "tags"
            options = {"local": "Use laptop", "server": "Use server"}
            if key == "name":
                if not conflict:
                    kind = "rename"
                detail = f"Laptop name: {a} · Server name: {b}"
            elif key == "sha256":
                if not conflict:
                    kind = "replace"
                detail = f"Different file bytes. Laptop {a[:12]} · Server {b[:12]}. Verify the recording before replacing."
                options = {"local": "Replace server file", "server": "Replace laptop file"}
            else:
                if not conflict:
                    options = (
                        {"local": "Upload tag"} if b == original else {"server": "Download tag"}
                    )
                detail = f"{key[4:]} · Laptop: {a!r} · Server: {b!r}"
            side = choose(track_id, name, kind, detail, options, key)
            return a if side == "local" else b

        # A newly encountered server track can share the laptop filename. Its
        # UUID and tags survive whichever file version the user explicitly picks.
        old = old or {}
        merged[uid] = {
            key: field(key, old.get(key), laptop[key], remote[key]) for key in ("name", "sha256")
        }
        previous = old.get("tags", {})
        tags = {}
        for key in sorted(previous.keys() | laptop["tags"].keys() | remote["tags"].keys()):
            value = field(
                f"tag:{key}", previous.get(key), laptop["tags"].get(key), remote["tags"].get(key)
            )
            if value is not None:
                tags[key] = value
        merged[uid]["tags"] = tags

    if decisions is not None:
        if decisions.keys() - {item["id"] for item in items}:
            raise ValueError("Unknown decision. Review a fresh plan.")
        _index(merged)
    items.sort(key=lambda item: (item["name"].casefold(), item["kind"], item["id"]))
    return items, deepcopy(merged)


def plan(base, local, server, *, local_tags=None):
    """Preview without writes. local_tags is an optional per-ID patch; null removes a tag."""
    return _merge(base, local, server, None, local_tags)[0]


def resolve(base, local, server, decisions, *, local_tags=None):
    """Resolve the exact reviewed inputs. The caller must check freshness before applying."""
    if not isinstance(decisions, dict):
        raise ValueError("Expected a set of review decisions")
    return _merge(base, local, server, decisions, local_tags)[1]
