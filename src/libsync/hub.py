"""Loopback library hub. A transaction publishes a revision only after its blobs exist."""

import argparse
import gzip
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import UUID, uuid4

from libsync.library import AUDIO
from libsync.media import byte_range, chunks, metadata

DIGEST = re.compile("[0-9a-f]{64}")
MAX_COMMIT = 64 * 1024 * 1024
CHUNK = 1024 * 1024
IMPORT_DEVICE = "rekordbox import"


class Problem(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def _uuid(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Expected a canonical UUID")


def _text(value):
    if not isinstance(value, str) or "\x00" in value:
        return False
    # Reject orphaned JSON surrogate escapes before generating a manifest.
    value.encode("utf-8")
    return True


def _validate(tracks):
    if not isinstance(tracks, dict):
        raise ValueError("Expected a track map")
    names = set()
    for key, item in tracks.items():
        _uuid(key)
        if not isinstance(item, dict) or set(item) != {"name", "sha256", "tags"}:
            raise ValueError("Invalid track fields")
        name, digest, tags = item["name"], item["sha256"], item["tags"]
        if (
            not _text(name)
            or Path(name).name != name
            or "\\" in name
            or Path(name).suffix.lower() not in AUDIO
            or len(name.encode()) > 255
            or any(ord(char) < 32 for char in name)
        ):
            raise ValueError("Expected a flat audio filename")
        normalized = unicodedata.normalize("NFC", name.casefold())
        if normalized in names:
            raise ValueError("File names collide")
        names.add(normalized)
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise ValueError("Invalid digest")
        if not isinstance(tags, dict) or not all(_text(k) and _text(v) for k, v in tags.items()):
            raise ValueError("Expected text tags")


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate keys")
    return obj


def _now():
    return datetime.now(UTC).isoformat()


def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _check_catalog(catalog, tracks):
    """The immutable import index refers to revision one, even after deletions."""
    if not isinstance(catalog, dict) or set(catalog) != {
        "playlists",
        "playlist_mappings",
        "folders",
        "source_checksums",
    }:
        raise ValueError("Invalid import catalog")
    if not isinstance(catalog["source_checksums"], dict) or not all(
        isinstance(catalog[k], list) for k in ("playlists", "playlist_mappings", "folders")
    ):
        raise ValueError("Invalid import metadata")
    membership = {uid: [] for uid in tracks}
    for entry in catalog["playlists"]:
        if (
            not isinstance(entry, dict)
            or not _text(entry.get("path"))
            or not isinstance(entry.get("ids"), list)
            or not all(isinstance(uid, str) and uid in tracks for uid in entry["ids"])
        ):
            raise ValueError("Invalid imported playlist")
        for uid in dict.fromkeys(entry["ids"]):
            membership[uid].append(entry["path"])
    if any(
        json.loads(tracks[uid]["tags"].get("playlists", "[]")) != paths
        for uid, paths in membership.items()
    ):
        raise ValueError("Playlist membership mismatch")


def _publish_catalog(root, catalog):
    """Publish once, allowing a retry only when the index is identical."""
    target = root / "catalog.json"
    data = json.dumps(catalog, ensure_ascii=False, separators=(",", ":")).encode()
    with tempfile.NamedTemporaryFile(dir=root) as temp:
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
        try:
            os.link(temp.name, target)
        except FileExistsError:
            if target.is_symlink() or target.read_bytes() != data:
                raise ValueError("Existing catalog does not match this import") from None
        _sync_dir(root)


def backup_states(archive, *, catalog_out=None):
    """Validate one full revision at a time before publishing the recovery copy."""
    with gzip.open(archive, "rb") as stream:
        line = stream.readline()
        suffix = b',"states":[\n'
        if not line.endswith(suffix):
            raise ValueError("Invalid backup header")
        header = json.loads(line[: -len(suffix)] + b"}", object_pairs_hook=_unique)
        if (
            not isinstance(header, dict)
            or type(header.get("version")) is not int
            or not (
                (header["version"] == 1 and set(header) == {"version", "hub"})
                or (header["version"] == 2 and set(header) == {"version", "hub", "catalog"})
            )
        ):
            raise ValueError("Unsupported backup")
        restored_id = header["hub"]
        _uuid(restored_id)
        rev = 0
        while True:
            line = stream.readline().rstrip(b"\n")
            item = json.loads(line.removesuffix(b","), object_pairs_hook=_unique)
            if (
                not isinstance(item, dict)
                or set(item) != {"hub", "revision", "at", "device", "summary", "tracks"}
                or type(item["revision"]) is not int
                or item["revision"] != rev
                or item["hub"] != restored_id
                or not all(_text(item[k]) for k in ("device", "summary", "at"))
                or datetime.fromisoformat(item["at"]).tzinfo is None
                or (rev == 0 and item["tracks"])
            ):
                raise ValueError("Inconsistent backup")
            _validate(item["tracks"])
            if rev == 1:
                if (item["device"] == IMPORT_DEVICE) != ("catalog" in header):
                    raise ValueError("Inconsistent import metadata")
                if "catalog" in header:
                    _check_catalog(header["catalog"], item["tracks"])
            yield item
            if not line.endswith(b","):
                break
            rev += 1
        if stream.read(3) != b"]}":
            raise ValueError("Incomplete backup")
        if "catalog" in header:
            if rev == 0:
                raise ValueError("Missing import revision")
            if catalog_out is not None:
                catalog_out.update(header["catalog"])


class Hub:
    """An append-only catalog. All processes sharing a DSN must use the same blob store."""

    def __init__(self, root: Path, dsn: str | None = None):
        self.root = Path(root)
        self.dsn = dsn
        self.blobs = self.root / "blobs"
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker = self.root / "hub-id"
        if any(p.is_symlink() for p in (self.root, self.blobs, marker, self.root / "hub.sqlite")):
            raise ValueError("Use a dedicated hub directory")
        self.blobs.mkdir(mode=0o700, exist_ok=True)
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS libsync_revisions (
                revision BIGINT PRIMARY KEY, hub TEXT NOT NULL, at TEXT NOT NULL,
                device TEXT NOT NULL, summary TEXT NOT NULL, tracks TEXT NOT NULL)""")
            self._lock(db)
            row = db.execute("SELECT hub FROM libsync_revisions WHERE revision=0").fetchone()
            if row is None:
                if marker.exists():
                    raise ValueError("Existing hub directory with missing catalog")
                self.id = str(uuid4())
                self._insert(db, 0, _now(), "", "Created library", {})
            else:
                self.id = row[0]
                if marker.read_text() != self.id:
                    raise ValueError("Wrong catalog for this hub directory")
        if row is None:
            with marker.open("x") as f:
                f.write(self.id)

    @contextmanager
    def _db(self):
        if self.dsn:
            import psycopg

            conn = psycopg.connect(self.dsn)
        else:
            conn = sqlite3.connect(self.root / "hub.sqlite", timeout=30)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _lock(self, db):
        # Acquire a writer lock before reading the current revision, across processes.
        if self.dsn:
            db.execute("LOCK TABLE libsync_revisions IN SHARE ROW EXCLUSIVE MODE")
        else:
            db.execute("BEGIN IMMEDIATE")

    def _insert(self, db, revision, at, device, summary, tracks, *, restored_id=None):
        sql = "INSERT INTO libsync_revisions VALUES (?,?,?,?,?,?)"
        db.execute(
            sql.replace("?", "%s") if self.dsn else sql,
            (revision, restored_id or self.id, at, device, summary, json.dumps(tracks)),
        )

    def _state(self, db, revision=None):
        sql = "SELECT revision,tracks,hub FROM libsync_revisions "
        if revision is None:
            row = db.execute(sql + "ORDER BY revision DESC LIMIT 1").fetchone()
        else:
            row = db.execute(
                sql + ("WHERE revision=%s" if self.dsn else "WHERE revision=?"), (revision,)
            ).fetchone()
        if not row:
            raise Problem(404, "Unknown revision")
        if row[2] != self.id:
            raise Problem(409, "Catalog identity changed. Reconnect to the hub.")
        return {"hub": self.id, "revision": row[0], "tracks": json.loads(row[1])}

    def state(self, revision=None):
        with self._db() as db:
            return self._state(db, revision)

    def history(self):
        with self._db() as db:
            rows = db.execute(
                "SELECT revision,at,summary FROM libsync_revisions WHERE revision > 0 ORDER BY revision DESC"
            )
            return [{"revision": rev, "at": at, "summary": summary} for rev, at, summary in rows]

    def blob(self, digest):
        if not DIGEST.fullmatch(digest):
            raise ValueError("Invalid digest")
        file = self.blobs / digest
        if not file.is_file() or file.is_symlink():
            raise Problem(404, "Blob unavailable")
        return file

    def upload(self, digest, stream, size):
        if not DIGEST.fullmatch(digest) or size <= 0:
            raise ValueError("Expected nonempty audio")
        hashed = hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=self.blobs) as staged:
            remaining = size
            while remaining:
                block = stream.read(min(remaining, CHUNK))
                if not block:
                    raise ValueError("Incomplete upload")
                hashed.update(block)
                staged.write(block)
                remaining -= len(block)
            if hashed.hexdigest() != digest:
                raise ValueError("Digest mismatch")
            staged.flush()
            os.fsync(staged.fileno())
            try:
                os.link(staged.name, self.blobs / digest)
            except FileExistsError:
                self._verify(digest)
            _sync_dir(self.blobs)

    def _verify(self, digest):
        with self.blob(digest).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise Problem(409, "Corrupt stored blob")

    def commit(self, payload, *, import_catalog=None):
        if not isinstance(payload, dict) or set(payload) != {"hub", "revision", "device", "tracks"}:
            raise ValueError("Invalid request fields")
        tracks, device = payload["tracks"], payload["device"]
        if not _text(device) or not device.strip() or len(device) > 255:
            raise ValueError("Invalid device name")
        _validate(tracks)
        if (device == IMPORT_DEVICE) != (import_catalog is not None):
            raise ValueError("Reserved import device")
        with self._db() as db:
            self._lock(db)
            old = self._state(db)
            revision = old["revision"]
            if (
                payload["hub"] != self.id
                or type(payload["revision"]) is not int
                or payload["revision"] != revision
            ):
                raise Problem(409, "Library changed. Review a fresh preview.")
            previous = old["tracks"]
            if tracks == previous:
                return old
            active = {track["sha256"] for track in previous.values()}
            for digest in {track["sha256"] for track in tracks.values()}:
                if digest in active:
                    self.blob(digest)
                else:
                    self._verify(digest)
            added = len(tracks.keys() - previous.keys())
            removed = len(previous.keys() - tracks.keys())
            edited = sum(tracks[k] != previous[k] for k in tracks.keys() & previous.keys())
            summary = f"{device} · {added} added, {edited} updated, {removed} removed"
            if import_catalog is not None:
                if revision:
                    raise ValueError("Import requires an empty hub")
                _check_catalog(import_catalog, tracks)
                _publish_catalog(self.root, import_catalog)
            self._insert(db, revision + 1, _now(), device, summary, tracks)
            return {"hub": self.id, "revision": revision + 1, "tracks": tracks}

    def backup(self, stream, revision=None):
        """Write one state per line inside a portable gzip JSON document."""
        with self._db() as db, gzip.GzipFile(fileobj=stream, mode="wb", mtime=0) as out:
            last = self._state(db, revision)["revision"]
            header = {"version": 1, "hub": self.id}
            sidecar = self.root / "catalog.json"
            imported = (
                last
                and db.execute("SELECT device FROM libsync_revisions WHERE revision=1").fetchone()[
                    0
                ]
                == IMPORT_DEVICE
            )
            if imported and not sidecar.exists():
                raise ValueError("Missing import catalog")
            if imported:
                if sidecar.is_symlink() or not sidecar.is_file():
                    raise ValueError("Invalid catalog path")
                catalog = json.loads(sidecar.read_bytes(), object_pairs_hook=_unique)
                _check_catalog(catalog, self._state(db, 1)["tracks"])
                header.update(version=2, catalog=catalog)
            out.write(json.dumps(header)[:-1].encode() + b',"states":[\n')
            # A server-side cursor avoids buffering an entire PostgreSQL catalog.
            cursor = db.cursor(name="libsync_backup") if self.dsn else db.cursor()
            if self.dsn:
                cursor.itersize = 1
            sql = "SELECT revision,at,device,summary,tracks FROM libsync_revisions WHERE revision<=? ORDER BY revision"
            cursor.execute(sql.replace("?", "%s") if self.dsn else sql, (last,))
            for rev, at, device, summary, tracks in cursor:
                state = {
                    "hub": self.id,
                    "revision": rev,
                    "at": at,
                    "device": device,
                    "summary": summary,
                    "tracks": json.loads(tracks),
                }
                out.write(json.dumps(state).encode() + (b",\n" if rev < last else b"\n"))
            out.write(b"]}")

    def restore(self, archive):
        """Offline only. Verify every historical blob before publishing any imported state."""
        with self._db() as db:
            self._lock(db)
            if self._state(db)["revision"] != 0:
                raise ValueError("Restore requires an empty catalog")
            verified = set()
            catalog = {}
            for item in backup_states(archive, catalog_out=catalog):
                rev = item["revision"]
                restored_id = item["hub"]
                for track in item["tracks"].values():
                    digest = track["sha256"]
                    if digest not in verified:
                        self._verify(digest)
                        verified.add(digest)
                if rev:
                    self._insert(
                        db,
                        rev,
                        item["at"],
                        item["device"],
                        item["summary"],
                        item["tracks"],
                        restored_id=restored_id,
                    )
                else:
                    sql = "UPDATE libsync_revisions SET hub=?,at=? WHERE revision=0"
                    db.execute(
                        sql.replace("?", "%s") if self.dsn else sql, (restored_id, item["at"])
                    )
            if catalog:
                _publish_catalog(self.root, catalog)
            elif (self.root / "catalog.json").exists():
                raise ValueError("Unexpected existing import catalog")
        self.id = restored_id
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as marker:
            marker.write(restored_id.encode())
            marker.flush()
            os.fsync(marker.fileno())
        os.replace(marker.name, self.root / "hub-id")
        _sync_dir(self.root)


class _Handler(BaseHTTPRequestHandler):
    timeout = 60

    def log_message(self, *args):
        # URLs can contain private track information.
        pass

    def _headers(self, status, size, content_type, extra=None):
        self._response_started = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()

    def _json(self, data, status=200, *, extra=None):
        if getattr(self, "_response_started", False):
            # A failed streamed download must end short, never append an error page.
            self.close_connection = True
            return
        payload = json.dumps(data).encode()
        extra = dict(extra or {})
        if len(payload) > 65536 and "gzip" in self.headers.get(
            "Accept-Encoding", ""
        ).lower().replace(" ", "").split(","):
            payload = gzip.compress(payload, compresslevel=3)
            extra["Content-Encoding"] = "gzip"
        self._headers(status, len(payload), "application/json", extra)
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_blob(self, file, mime="application/octet-stream"):
        with file.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            headers = {"Accept-Ranges": "bytes"}
            header = self.headers.get("Range")
            interval = byte_range(header, size)
            if not interval:
                self._headers(
                    416, 0, "application/octet-stream", {"Content-Range": f"bytes */{size}"}
                )
                return
            start, end = interval
            if header:
                stream.seek(start)
                headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
            self._headers(206 if header else 200, end - start, mime, headers)
            if self.command != "HEAD":
                for chunk in chunks(stream, end - start):
                    self.wfile.write(chunk)

    def _length(self):
        if (
            "Transfer-Encoding" in self.headers
            or len(self.headers.get_all("Content-Length", [])) != 1
        ):
            raise Problem(411, "Content length required")
        size = int(self.headers["Content-Length"])
        if size < 1:
            raise ValueError("Expected nonempty request body")
        return size

    def _dispatch(self):
        if not hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), self.server.authorization
        ):
            raise Problem(401, "Authentication required")
        hub = self.server.hub
        path = self.path
        blob = re.fullmatch(r"/blobs/([0-9a-f]{64})", path)
        if self.command == "PUT" and blob:
            size = self._length()
            hub.upload(blob[1], self.rfile, size)
            self._json({"sha256": blob[1], "size": size})
        elif self.command == "POST" and path == "/commit":
            size = self._length()
            if size > MAX_COMMIT:
                raise Problem(413, "Catalog too large")
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError("Incomplete request")
            self._json(hub.commit(json.loads(raw, object_pairs_hook=_unique)))
        elif self.command not in ("GET", "HEAD"):
            raise Problem(404, "Unknown endpoint")
        elif match := re.fullmatch(r"/media/([0-9a-f]{64})", path):
            with hub.blob(match[1]).open("rb") as stream:
                self._json(metadata(stream))
        elif blob:
            self._send_blob(hub.blob(blob[1]))
        elif match := re.fullmatch(r"/state(?:/([0-9]{1,18}))?", path):
            self._json(hub.state(int(match[1]) if match[1] else None))
        elif path == "/history":
            self._json(hub.history())
        elif match := re.fullmatch(r"/backup(?:\?revision=([0-9]{1,18}))?", path):
            with tempfile.TemporaryFile() as temp:
                hub.backup(temp, int(match[1]) if match[1] else None)
                self._headers(200, temp.tell(), "application/gzip")
                if self.command != "HEAD":
                    temp.seek(0)
                    shutil.copyfileobj(temp, self.wfile, CHUNK)
        else:
            raise Problem(404, "Unknown endpoint")

    def _handle(self):
        try:
            self._dispatch()
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Problem as exc:
            self._json({"error": str(exc)}, exc.status)
        except (ValueError, RecursionError):
            self._json({"error": "Invalid request data"}, 400)
        except Exception:
            self._json({"error": "Hub storage unavailable"}, 500)

    do_HEAD = do_GET = do_POST = do_PUT = _handle


def make_server(hub: Hub, token: str, port: int = 0):
    if not token or not token.strip():
        raise ValueError("Set LIBSYNC_HUB_TOKEN before serving")
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    server.hub = hub
    server.authorization = f"Bearer {token}".encode()
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--dsn",
        default=os.environ.get("LIBSYNC_HUB_DSN"),
        help="PostgreSQL DSN. Omit for SQLite demo.",
    )
    parser.add_argument(
        "--restore", type=Path, help="Import into a new hub from a gzip backup, then exit"
    )
    args = parser.parse_args()
    hub = Hub(args.root, args.dsn)
    if args.restore:
        hub.restore(args.restore)
        return
    with make_server(hub, os.environ.get("LIBSYNC_HUB_TOKEN", ""), args.port) as server:
        print(f"Hub listening on http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
