"""Loopback-only browser gateway. The hub token stays on the laptop."""

import argparse
import os
import re
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

from libsync import desk
from libsync.client import Client


class Viewer(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *args):
        pass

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
                "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            )
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(page)
            return
        elif not re.fullmatch(r"/(catalog|history|(cover|play)/[a-f0-9-]{36})", self.path):
            self.send_error(404)
            return
        if "Range" in self.headers:
            headers["Range"] = self.headers["Range"]
        try:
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


def serve(port, token, local_port=0):
    if not token.strip():
        raise ValueError("Missing token")
    server = ThreadingHTTPServer(("127.0.0.1", local_port), Viewer)
    server.base = f"http://127.0.0.1:{port}"
    server.token = token
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    client = Client(args.workspace, os.environ["LIBSYNC_HUB_TOKEN"])
    with (
        serve(client.read()["port"], client.token, 8788) as server,
        desk.serve(client, 8789) as sync,
    ):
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
