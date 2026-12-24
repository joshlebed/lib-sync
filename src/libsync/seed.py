"""One-time, offline import of a verified Rekordbox recovery kit into an empty hub."""

import argparse
import csv
import hashlib
import io
import json
import os
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlsplit
from uuid import NAMESPACE_URL, uuid5

from libsync.hub import IMPORT_DEVICE, Hub, _validate
from libsync.media import metadata


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _nfc(name):
    return unicodedata.normalize("NFC", name)


def _uid(key):
    return str(uuid5(NAMESPACE_URL, f"urn:libsync:{key}"))


def _verified(kit, checks, pattern):
    files = list(kit.glob(pattern))
    if len(files) != 1 or files[0].is_symlink():
        raise ValueError(f"Expected one regular file matching {pattern}")
    path = files[0]
    payload = path.read_bytes()
    if checks.get(path.name) != hashlib.sha256(payload).hexdigest():
        raise ValueError(f"Invalid checksum for {path.name}")
    return payload


def _csv(kit, checks, pattern):
    rows = list(csv.DictReader(io.StringIO(_verified(kit, checks, pattern).decode("utf-8-sig"))))
    if any(None in row or None in row.values() for row in rows):
        raise ValueError("Malformed mapping row")
    return rows


def _playlist_index(root, registered, skipped):
    playlists, folders = [], []

    def visit(node, parents):
        parts = [*parents, node.attrib["Name"]]
        if node.get("Type") == "0":
            folders.append(parts)
            for child in node:
                visit(child, parts)
            return
        if (
            node.get("Type") != "1"
            or node.get("KeyType") != "0"
            or len(node) != int(node.attrib["Entries"])
        ):
            raise ValueError("Expected an ordered playlist with track IDs")
        keys = [item.attrib["Key"] for item in node]
        if set(keys) - skipped - registered.keys():
            raise ValueError("Playlist references an unknown track")
        ids = [registered[k] for k in keys if k not in skipped]
        playlists.append({"path": " / ".join(parts), "parts": parts, "ids": ids})

    (tree,) = root.findall("./PLAYLISTS/NODE")
    for node in tree:
        visit(node, [])
    return playlists, folders


def read_kit(kit):
    """Index only local media. Preserve negative matches and playlist order verbatim."""
    checks = json.loads((kit / "checks.json").read_bytes())
    manifest = json.loads(_verified(kit, checks, "audio.json"))
    files = {_nfc(name): sha for name, sha in manifest.items()}
    if len(files) != len(manifest):
        raise ValueError("Duplicate normalized filename")
    root = ET.fromstring(_verified(kit, checks, "*.xml"))
    rows = _csv(kit, checks, "libsync_song_mapping_cache*.csv")
    mapping = {row["Rekordbox id"]: row for row in rows}
    if len(mapping) != len(rows):
        raise ValueError("Duplicate Rekordbox mapping")
    tracks, registered, skipped = {}, {}, set()
    (collection,) = root.findall("COLLECTION")
    if not len(collection) or len(collection) != int(collection.attrib["Entries"]):
        raise ValueError("Incomplete collection")
    for entry in collection:
        attrs = entry.attrib
        rid = attrs["TrackID"]
        if not rid or rid in registered or rid in skipped:
            raise ValueError("Invalid or duplicate track ID")
        location = attrs["Location"]
        if location.startswith("file://localhostsoundcloud:tracks:"):
            skipped.add(rid)
            continue
        url = urlsplit(location)
        name = _nfc(unquote(url.path.rsplit("/", 1)[-1], errors="strict"))
        if url.scheme != "file" or url.netloc not in ("", "localhost") or name not in files:
            raise ValueError(f"Missing or unsupported local file for track {rid}")
        uid = registered[rid] = _uid(f"rekordbox:{rid}")
        match = mapping.get(rid, {})
        tags = {
            "artist": attrs.get("Artist", ""),
            "title": attrs.get("Name", ""),
            "album": attrs.get("Album", ""),
            "genre": attrs.get("Genre", ""),
            "comments": attrs.get("Comments", ""),
            "rating": str(round(int(attrs.get("Rating", "0")) / 51)),
            "bpm": attrs.get("AverageBpm", ""),
            "key": attrs.get("Tonality", ""),
            "rekordbox_id": rid,
            "spotify": match.get("Spotify URI", ""),
            "mapping": _json(match),
            "attributes": _json(attrs),
            "cues": _json([item.attrib for item in entry.findall("POSITION_MARK")]),
            "tempo": _json([item.attrib for item in entry.findall("TEMPO")]),
        }
        tracks[uid] = {"name": name, "sha256": files.pop(name), "tags": tags}
    if not tracks or mapping.keys() - registered.keys():
        raise ValueError("Empty local library or unmatched mapping")
    playlists, folders = _playlist_index(root, registered, skipped)
    membership = {uid: [] for uid in tracks}
    for playlist in playlists:
        for uid in dict.fromkeys(playlist["ids"]):
            membership[uid].append(playlist["path"])
    for uid, paths in membership.items():
        tracks[uid]["tags"]["playlists"] = _json(paths)
    for name, sha in files.items():
        tracks[_uid(f"inbox:{name}")] = {
            "name": name,
            "sha256": sha,
            "tags": {"review": "pending", "playlists": "[]"},
        }
    _validate(tracks)
    catalog = {
        "playlists": playlists,
        "folders": folders,
        "playlist_mappings": _csv(kit, checks, "libsync_spotify_playlist_mapping_cache*.csv"),
        "source_checksums": checks,
    }
    return tracks, catalog


def _audio_files(audio, tracks):
    paths = {}
    for path in audio.iterdir():
        name = _nfc(path.name)
        if path.suffix.lower() not in (".flac", ".mp3"):
            continue
        if name in paths or path.is_symlink() or not path.is_file():
            raise ValueError("Ambiguous or unsafe audio source")
        paths[name] = path

    for item in tracks.values():
        name = item["name"]
        if name not in paths:
            raise ValueError(f"Missing audio file: {name}")
        tags = item["tags"]
        if tags.get("review") != "pending":
            continue
        if name.lower().endswith(".flac"):
            with paths[name].open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != item["sha256"]:
                    raise ValueError("Original FLAC checksum mismatch")
            target = Path(name).with_suffix(".mp3").name
            if target not in paths:
                raise ValueError("Missing converted MP3")
            tags.update(source_name=name, source_sha256=item["sha256"])
            name = item["name"] = target
            with paths[name].open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            if digest != os.getenv("LIBSYNC_CONVERTED_SHA256", digest):
                raise ValueError("Converted MP3 checksum mismatch")
            item["sha256"] = digest
        with paths[name].open("rb") as f:
            info = metadata(f, lazy=True)
        tags.update({k: info.get(k, "") for k in ("artist", "title", "album")})
    _validate(tracks)
    return paths


def seed(kit, audio, hub):
    state = hub.state()
    if state["revision"] or state["tracks"]:
        raise ValueError("Import requires an empty hub")
    tracks, catalog = read_kit(kit)
    paths = _audio_files(audio, tracks)
    for index, item in enumerate(tracks.values(), 1):
        with paths[item["name"]].open("rb") as f:
            hub.upload(item["sha256"], f, os.fstat(f.fileno()).st_size)
        if index % 100 == 0:
            print(f"Verified {index}/{len(tracks)} files", flush=True)
    return hub.commit({**state, "device": IMPORT_DEVICE, "tracks": tracks}, import_catalog=catalog)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path)
    parser.add_argument("audio", type=Path, nargs="?")
    parser.add_argument("root", type=Path, nargs="?")
    parser.add_argument("--inspect", action="store_true")
    args = parser.parse_args()
    if args.inspect:
        tracks, catalog = read_kit(args.kit)
        print(
            f"{len(catalog['playlists'])} playlists, {len(catalog['playlist_mappings'])} playlist mappings"
        )
    else:
        if not args.audio or not args.root:
            parser.error("Supply KIT AUDIO ROOT or KIT --inspect")
        hub = Hub(args.root, os.getenv("LIBSYNC_DSN"))
        tracks = seed(args.kit, args.audio, hub)["tracks"]
    pending = sum(t["tags"].get("review") == "pending" for t in tracks.values())
    mapped = sum(bool(t["tags"].get("spotify")) for t in tracks.values())
    print(f"{len(tracks) - pending} registered, {pending} pending, {mapped} mapping decisions")


if __name__ == "__main__":
    main()
