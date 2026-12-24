"""Loopback-only browser gateway. The hub token stays on the laptop."""

import argparse
import base64
import json
import os
import re
import stat
import threading
import webbrowser
import zlib
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

from libsync import desk
from libsync.catalog import display_catalog
from libsync.client import Client
from libsync.hub import backup_states
from libsync.media import TYPES, byte_range, chunks, metadata

SNAPSHOT_ERRORS = (OSError, EOFError, ValueError, RecursionError, zlib.error)


class Viewer(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *args):
        pass

    def send_data(self, data, mime="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def local_media(self, kind, uid):
        # Only the authenticated catalog or a validated backup can select cached files.
        track = self.server.tracks.get(uid)
        if not track or not re.fullmatch("[0-9a-f]{64}", track["sha256"]):
            return False
        try:
            fd = os.open(
                self.server.cache / track["sha256"], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            )
        except OSError:
            return False
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return False
            if kind == "cover":
                # A virtualized table remounts rows on scroll. Reuse decoded art by
                # content digest, without leaving listening history in the browser.
                digest = track["sha256"]
                thumbnails = self.server.thumbnails
                with self.server.index_lock:
                    data = thumbnails.get(digest)
                    if data is not None:
                        thumbnails.move_to_end(digest)
                if data is None:
                    url = metadata(stream).get("cover")
                    data = base64.b64decode(url.split(",", 1)[1]) if url else b""
                    with self.server.index_lock:
                        thumbnails[digest] = data
                        if len(thumbnails) > 512:
                            thumbnails.popitem(last=False)
                self.send_response(200 if data else 204)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
                return True
            header = self.headers.get("Range")
            size = info.st_size
            interval = byte_range(header, size)
            start, end = interval or (0, 0)
            self.send_response(416 if not interval else 206 if header else 200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Type",
                TYPES.get(Path(track["name"]).suffix.lower(), "application/octet-stream"),
            )
            self.send_header("Content-Length", str(end - start))
            if header is not None:
                self.send_header(
                    "Content-Range",
                    f"bytes {start}-{end - 1}/{size}" if interval else f"bytes */{size}",
                )
            self.end_headers()
            if self.command != "HEAD":
                stream.seek(start)
                for chunk in chunks(stream, end - start):
                    self.wfile.write(chunk)
            return True

    def handle_request(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if (
            self.headers.get_all("Host") != [host]
            or self.headers.get("Origin", "http://" + host) != "http://" + host
            or self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none")
            or self.headers.get("Transfer-Encoding")
        ):
            self.send_error(403)
            return
        body = None
        headers = {"Authorization": "Bearer " + self.server.token}
        if self.command == "POST":
            lengths = self.headers.get_all("Content-Length", [])
            if (
                self.path != "/edit"
                or self.headers.get("X-libsync") != "1"
                or len(lengths) != 1
                or not re.fullmatch("[0-9]{1,7}", lengths[0])
                or not 0 < int(lengths[0]) <= 1024 * 1024
            ):
                self.send_error(400)
                return
            body = self.rfile.read(int(lengths[0]))
            headers["X-libsync"] = "1"
        elif self.path == "/":
            page = Path(__file__).with_name("catalog.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            )
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(page)
            return
        elif asset := re.fullmatch(r"/(?:tree|filters|table)\.(js|css)", self.path):
            try:
                data = Path(__file__).with_name(self.path[1:]).read_bytes()
            except OSError:
                self.send_error(404)
                return
            mime = "text/javascript" if asset[1] == "js" else "text/css"
            self.send_data(data, mime + "; charset=utf-8")
            return
        elif self.path == "/snapshot":
            if self.server.offline is not None:
                self.send_data(self.server.offline["/catalog"])
            elif self.server.cache is None:
                self.send_error(404)
            else:
                try:
                    data = local_snapshot(self.server, self.server.cache.parent)
                except SNAPSHOT_ERRORS:
                    self.send_error(404, "No saved catalog available")
                else:
                    self.send_data(data["/catalog"])
            return
        elif not re.fullmatch(r"/(catalog|history|(cover|play)/[a-f0-9-]{36})", self.path):
            self.send_error(404)
            return
        if "Range" in self.headers:
            headers["Range"] = self.headers["Range"]
        try:
            media = re.fullmatch(r"/(play|cover)/([a-f0-9-]{36})", self.path)
            if media and self.local_media(*media.groups()):
                return
            if self.server.offline is not None:
                if self.command == "POST":
                    self.send_error(403, "Offline library is read-only")
                    return
                data = self.server.offline.get(self.path)
                if data is None:
                    self.send_error(404)
                    return
                self.send_data(data)
                return
            with requests.Session() as session:
                session.trust_env = False
                with session.request(
                    self.command,
                    self.server.base + self.path,
                    headers=headers,
                    data=body,
                    stream=True,
                    allow_redirects=False,
                    timeout=(5, 60),
                ) as response:
                    if (
                        self.server.cache
                        and self.path == "/catalog"
                        and self.command == "GET"
                        and response.status_code == 200
                    ):
                        live = response.json()
                        with self.server.index_lock:
                            if live["revision"] >= self.server.live_revision:
                                self.server.tracks = live["tracks"]
                                self.server.live_revision = live["revision"]
                        self.send_data(response.content)
                        return
                    self.send_response(response.status_code)
                    for name in (
                        "Content-Length",
                        "Content-Type",
                        "Content-Range",
                        "Accept-Ranges",
                        "Content-Encoding",
                    ):
                        if name in response.headers:
                            self.send_header(name, response.headers[name])
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    if self.command != "HEAD":
                        for chunk in response.raw.stream(65536, decode_content=False):
                            self.wfile.write(chunk)
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except requests.RequestException:
            self.send_error(502, "Reconnect the hub tunnel")

    do_GET = do_POST = do_HEAD = handle_request


def serve(port, token, local_port=0, *, cache=None):
    if not token.strip():
        raise ValueError("Missing token")
    server = ThreadingHTTPServer(("127.0.0.1", local_port), Viewer)
    server.base = f"http://127.0.0.1:{port}"
    server.token = token
    server.cache = cache
    server.tracks = {}
    server.offline = None
    server.index_lock = threading.Lock()
    server.thumbnails = OrderedDict()
    server.live_revision = -1
    server.snapshot_lock = threading.Lock()
    server.snapshot_key = None
    return server


def local_snapshot(server, workspace):
    """Reload after atomic backup replacement. A late snapshot must never roll back live playback."""
    archive = workspace / "backups" / "catalog.json.gz"
    with server.snapshot_lock:
        stat_info = archive.stat()
        key = (stat_info.st_dev, stat_info.st_ino, stat_info.st_mtime_ns, stat_info.st_size)
        if key == server.snapshot_key:
            return server.snapshot
        history = []
        sidecar = {}
        for state in backup_states(archive, catalog_out=sidecar):
            if state["revision"]:
                history.append({k: state[k] for k in ("revision", "at", "summary")})
        data = display_catalog(state, sidecar)
        data["offline"] = True
        snapshot = {
            "/catalog": json.dumps(data, ensure_ascii=False).encode(),
            "/history": json.dumps(history[::-1]).encode(),
        }
        with server.index_lock:
            if server.live_revision < 0:
                server.tracks = data["tracks"]
        server.snapshot = snapshot
        server.snapshot_key = key
        return snapshot


def open_snapshot(server, workspace):
    server.offline = local_snapshot(server, workspace)
    if server.cache is None:
        server.cache = workspace / "blobs"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    client = Client(args.workspace, os.environ["LIBSYNC_HUB_TOKEN"])
    with (
        serve(client.read()["port"], client.token, 8788, cache=client.root / "blobs") as server,
        desk.serve(client, 8789) as sync,
    ):
        if args.offline:
            try:
                open_snapshot(server, client.root)
            except SNAPSHOT_ERRORS:
                parser.error("No readable saved library. Connect to the hub and sync first.")
            client.token = ""
        threading.Thread(target=sync.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:8788/"
        print(
            f"Library  {url}\nSync     http://127.0.0.1:8789/\nKeep this window open.", flush=True
        )
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            sync.shutdown()


if __name__ == "__main__":
    main()
