"""Compare an ordered Spotify snapshot with current libsync tracks without writing either."""

import json
import re
import unicodedata
from collections import Counter, defaultdict

from libsync.spotify_read import ID

LEGACY_NAME = "Rekordbox playlist name (need to replace with path)"
REMOTE_ID = "Spotify playlist id"


def playlist_links(catalog):
    """Resolve legacy leaf names only if both sides are unambiguous."""
    rows = catalog.get("playlist_mappings", [])
    local = defaultdict(list)
    for playlist in catalog.get("playlists", []):
        parts = playlist.get("parts") or [playlist["path"]]
        local[parts[-1]].append((parts, set(playlist["ids"])))
    keys = Counter(r.get(LEGACY_NAME) for r in rows)
    remote = Counter(r.get(REMOTE_ID) for r in rows)
    links, issues = {}, []
    for row in rows:
        pid, name = row.get(REMOTE_ID, ""), row.get(LEGACY_NAME, "")
        if name == "Collection":
            reason = "Synthetic collection"
        elif not ID.fullmatch(pid):
            reason = "Invalid Spotify ID"
        elif not local.get(name):
            reason = "No local playlist"
        elif len(local[name]) != 1 or keys[name] != 1 or remote[pid] != 1:
            reason = "Ambiguous mapping"
        else:
            links[pid] = local[name][0]
            continue
        issues.append(dict(name=name or "Unnamed playlist", reason=reason))
    for name, entries in local.items():
        if name not in keys:
            issues.extend(
                dict(name=" / ".join(parts), reason="No Spotify link") for parts, _ in entries
            )
    return links, issues


def _key(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    base = re.split(r"\s*(?:\(|\[| – | - | feat\.?)", text, maxsplit=1)[0]
    return " ".join(re.findall(r"\w+", base))


def compare(tracks, links, snapshots):
    by_uri, uncertain, by_title = (defaultdict(set) for _ in range(3))
    for uid, track in tracks.items():
        tags = track["tags"]
        if tags.get("review") == "dismissed":
            continue
        uri = tags.get("spotify", "")
        if uri.startswith("libsync:"):
            continue
        if uri:
            try:
                match = json.loads(tags.get("mapping", "{}"))
            except ValueError:
                match = None
            review = (
                not isinstance(match, dict)
                or match.get("Retry auto match (input)")
                or match.get("Spotify URL (input)")
                or tags.get("review") == "pending"
            )
            (uncertain if review else by_uri)[uri].add(uid)
        title = tags.get("title") or track["name"].rsplit(".", 1)[0].split(" - ")[-1]
        if key := _key(title):
            by_title[key].add(uid)

    rows = {}
    for pid, snapshot in snapshots.items():
        for pos, item in enumerate(snapshot["items"], 1):
            if "skip" in item:
                continue
            uri = item["uri"]
            matches = by_uri[uri]
            if uri not in rows:
                candidates = uncertain[uri] | by_title[_key(item["title"])]
                if uncertain[uri] or (
                    not matches
                    and (candidates or not item["artist"] or item["title"] == "Unknown track")
                ):
                    group = "review"
                elif matches:
                    group = "owned"
                else:
                    group = "find"
                rows[uri] = dict(
                    **{k: v for k, v in item.items() if k != "added"},
                    addedTo=[],
                    group=group,
                    sources={},
                    gaps=[],
                    candidates=[
                        tracks[uid]["name"]
                        for uid in sorted(matches if group == "owned" else candidates | matches)
                    ],
                )
            row = rows[uri]
            if pid not in row["sources"] and matches and not matches.intersection(links[pid][1]):
                row["gaps"].append(pid)
            if item.get("added") and pid not in row["addedTo"]:
                row["addedTo"].append(pid)
            row["sources"].setdefault(pid, []).append(pos)
    return sorted(rows.values(), key=lambda r: (not r["addedTo"], r["title"].casefold(), r["uri"]))
