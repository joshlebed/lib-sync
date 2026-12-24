"""Authenticated catalog API, served beside the sync API over an SSH tunnel."""

import base64
import gzip
import hmac
import json
import os
import re
import threading
from functools import lru_cache
from http.server import ThreadingHTTPServer
from pathlib import Path

from libsync.hub import Hub, Problem, _Handler, _unique
from libsync.media import TYPES, metadata

# Keep source paths, mapping notes and analysis data out of the browser response.
ATTRIBUTES = {
    "TotalTime": "duration",
    "DateAdded": "added",
    "Year": "year",
    "PlayCount": "plays",
    "BitRate": "bitrate",
    "TrackNumber": "trackNumber",
    "Composer": "composer",
    "Colour": "color",
    "Color": "color",
    "Album": "album",
    "Label": "label",
    "Mix": "mix",
    "Remixer": "remixer",
    "SampleRate": "sampleRate",
    "Kind": "kind",
}
FIELDS = {
    *ATTRIBUTES.values(),
    "artist",
    "title",
    "genre",
    "comments",
    "labels",
    "rating",
    "review",
    "key",
    "bpm",
    "rekordbox_id",
    "spotify",
}


def labels(tags):
    """Expose imported My Tag comments without rewriting the original XML fields."""
    if "labels" in tags:
        return tags["labels"]
    match = re.fullmatch(r"\s*/\*([^*]*)\*/\s*", tags.get("comments", ""))
    if not match:
        return ""
    return ", ".join(x.strip() for x in match[1].split("/") if x.strip())


def change_labels(tags, values, operation):
    existing = [v.strip() for v in labels(tags).split(",") if v.strip()]
    incoming = [v.strip() for v in values.split(",") if v.strip()]
    if not incoming:
        raise ValueError
    if operation == "add_labels":
        seen = {v.casefold() for v in existing}
        for value in incoming:
            if value.casefold() not in seen:
                existing.append(value)
                seen.add(value.casefold())
    else:
        remove = {v.casefold() for v in incoming}
        existing = [v for v in existing if v.casefold() not in remove]
    result = ", ".join(existing)
    if len(result) > 4096:
        raise ValueError
    return result


def display_tracks(state):
    tracks = {}
    for uid, item in state["tracks"].items():
        tags = {k: v for k, v in item["tags"].items() if k in FIELDS}
        if source := item["tags"].get("attributes"):
            try:
                attrs = json.loads(source)
            except (ValueError, RecursionError):
                attrs = None
            if isinstance(attrs, dict):
                for key, field in ATTRIBUTES.items():
                    if isinstance(attrs.get(key), str) and attrs[key]:
                        tags.setdefault(field, attrs[key])
        tags["labels"] = labels(tags)
        tracks[uid] = {**item, "tags": tags}
    return tracks


def display_catalog(state, sidecar):
    """One presentation format for both the authenticated API and local backups."""
    return {
        "revision": state["revision"],
        "tracks": display_tracks(state),
        "folders": sidecar.get("folders", []),
        "playlists": [
            {
                "path": entry["path"],
                "ids": entry["ids"],
                "parts": entry.get("parts") or entry["path"].split(" / "),
            }
            for entry in sidecar.get("playlists", [])
        ],
    }


def edit(hub, payload):
    if not isinstance(payload, dict) or set(payload) != {"ids", "revision", "changes"}:
        raise ValueError
    ids, changes = payload["ids"], payload["changes"]
    if (
        not isinstance(ids, list)
        or not ids
        or not all(isinstance(uid, str) for uid in ids)
        or len(set(ids)) != len(ids)
        or not isinstance(changes, dict)
        or not changes
        or changes.keys()
        - {"genre", "comments", "labels", "rating", "review", "add_labels", "remove_labels"}
        or len(changes.keys() & {"labels", "add_labels", "remove_labels"}) > 1
        or not all(isinstance(v, str) and len(v) <= 4096 for v in changes.values())
        or ("rating" in changes and changes["rating"] not in {"0", "1", "2", "3", "4", "5"})
        or ("review" in changes and changes["review"] not in {"approved", "dismissed"})
    ):
        raise ValueError
    state = hub.state()
    if type(payload["revision"]) is not int or payload["revision"] != state["revision"]:
        raise Problem(409, "Library changed. Reload before editing.")
    updates = changes.copy()
    operation = next(iter(updates.keys() & {"add_labels", "remove_labels"}), None)
    adjusted = {}
    if operation:
        values = updates.pop(operation)
    for uid in ids:
        if uid not in state["tracks"]:
            raise ValueError
        tags = state["tracks"][uid]["tags"]
        if "review" in changes and tags.get("review") != "pending":
            raise ValueError
        if operation:
            adjusted[uid] = tags["labels"] = change_labels(tags, values, operation)
        elif "comments" in updates:
            tags.setdefault("labels", labels(tags))
        tags.update(updates)
    new = hub.commit({**state, "device": "libsync web"})
    return {"revision": new["revision"], **({"labels": adjusted} if adjusted else {})}


@lru_cache(maxsize=512)
def cover(file):
    with file.open("rb") as stream:
        data = metadata(stream).get("cover")
    return base64.b64decode(data.split(",", 1)[1]) if data else b""


class Catalog(_Handler):
    def _bytes(self, data, mime, extra=None):
        self._headers(200, len(data), mime, extra)
        if self.command != "HEAD":
            self.wfile.write(data)

    def _index(self):
        hub = self.server.hub
        with self.server.index_lock:
            with hub._db() as db:
                rev = db.execute("SELECT MAX(revision) FROM libsync_revisions").fetchone()[0]
            if self.server.index is None or self.server.index[0] != rev:
                state = hub.state()
                sidecar = hub.root / "catalog.json"
                catalog = display_catalog(
                    state, json.loads(sidecar.read_bytes()) if sidecar.exists() else {}
                )
                data = json.dumps(catalog, ensure_ascii=False).encode()
                self.server.index = (
                    state["revision"],
                    catalog["tracks"],
                    data,
                    gzip.compress(data, compresslevel=4),
                )
            return self.server.index

    def _dispatch(self):
        if not hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), self.server.authorization
        ):
            raise Problem(401, "Authentication required")
        if self.path == "/edit" and self.command == "POST":
            size = self._length()
            if size > 1024 * 1024 or self.headers.get("X-libsync") != "1":
                raise ValueError
            self._json(
                edit(self.server.hub, json.loads(self.rfile.read(size), object_pairs_hook=_unique))
            )
            return
        if self.command in {"GET", "HEAD"}:
            if self.path == "/catalog":
                _, _, data, zipped = self._index()
                if "gzip" in self.headers.get("Accept-Encoding", ""):
                    self._bytes(zipped, "application/json", {"Content-Encoding": "gzip"})
                else:
                    self._bytes(data, "application/json")
                return
            if m := re.fullmatch(r"/(cover|play)/([a-f0-9-]{36})", self.path):
                track = self._index()[1].get(m[2])
                if not track:
                    raise Problem(404, "Unknown track")
                file = self.server.hub.blob(track["sha256"])
                if m[1] == "play":
                    self._send_blob(
                        file,
                        TYPES.get(Path(track["name"]).suffix.lower(), "application/octet-stream"),
                    )
                elif data := cover(file):
                    self._bytes(data, "image/jpeg")
                else:
                    self._headers(204, 0, "image/jpeg")
                return
        super()._dispatch()


def serve(hub, token, address=("127.0.0.1", 0)):
    if not token.strip():
        raise ValueError
    server = ThreadingHTTPServer(address, Catalog)
    server.hub = hub
    server.authorization = f"Bearer {token}".encode()
    server.index = None
    server.index_lock = threading.Lock()
    return server


if __name__ == "__main__":
    with serve(
        Hub(Path("/data"), os.environ["LIBSYNC_DSN"]),
        os.environ["LIBSYNC_HUB_TOKEN"],
        ("0.0.0.0", 8787),
    ) as api:
        api.serve_forever()
