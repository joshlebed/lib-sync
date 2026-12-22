"""On-demand laptop review via a loopback browser or the terminal."""

import argparse
import contextlib
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

from libsync.client import Client, initialize

ERRORS = (OSError, ValueError, requests.RequestException)


class Handler(BaseHTTPRequestHandler):
    def respond(self, code, body, html=False):
        data = body if html else json.dumps(body).encode()
        self.send_response(code)
        self.send_header(
            "Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src data:; frame-ancestors 'none'; base-uri 'none'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self):
        host = f"127.0.0.1:{self.server.server_port}"
        client = self.server.client
        if (
            self.headers.get("Host") != host
            or self.headers.get("Origin", "http://" + host) != "http://" + host
        ):
            return self.respond(403, {"error": "Open the local URL"})
        if self.command == "GET":
            if self.path == "/":
                return self.respond(200, Path(__file__).with_name("desk.html").read_bytes(), True)
            if self.path == "/api/status":
                return self.respond(200, client.status())
        elif self.command == "POST":
            if (
                self.headers.get("X-Libsync") != "1"
                or self.headers.get_content_type() != "application/json"
            ):
                return self.respond(403, {"error": "Use the local review page"})
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4 * 1024 * 1024:
                raise ValueError("Invalid request size")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            if self.path == "/api/preview":
                return self.respond(200, client.preview())
            if self.path == "/api/resume":
                return self.respond(200, client.resume())
            if (
                self.path == "/api/apply"
                and isinstance(body.get("decisions"), dict)
                and all(isinstance(v, str) for v in body["decisions"].values())
            ):
                return self.respond(200, client.apply(body.get("token"), body["decisions"]))
        return self.respond(404, {"error": "Unknown action"})

    def do_GET(self):
        try:
            self.dispatch()
        except ERRORS as exc:
            self.respond(409, {"error": str(exc)})

    do_POST = do_GET

    def log_message(self, *args):
        pass


def serve(client, port=0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.client = client
    return server


def interactive(client):
    preview = client.preview()
    decisions = {}
    print(f"Revision {preview['revision']} · {preview['tracks']} local tracks")
    for row in preview["items"]:
        print(row["name"], row["detail"])
        choice = row["default"]
        if not choice:
            for option in row["choices"]:
                print(option["value"], option["label"])
            choice = input("Choose a side or press Return to cancel: ").strip()
            if not choice:
                return
        decisions[row["id"]] = choice
    if input("Type sync to apply this review and refresh recovery data: ") == "sync":
        return client.apply(preview["token"], decisions)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init")
    init.add_argument("--device", required=True)
    init.add_argument("--hub-port", type=int, default=8787)
    commands.add_parser("web").add_argument("--port", type=int, default=0)
    for cmd in ("status", "preview", "sync", "resume", "tracks"):
        commands.add_parser(cmd)
    tag = commands.add_parser("tag")
    tag.add_argument("id")
    tag.add_argument("field")
    tag.add_argument("value", nargs="?")
    restore = commands.add_parser("restore")
    restore.add_argument("revision", type=int)
    restore.add_argument("--track")
    args = parser.parse_args(argv)
    try:
        if args.action == "init":
            initialize(args.workspace, args.device, args.hub_port)
            return
        client = Client(args.workspace, os.environ.get("LIBSYNC_HUB_TOKEN", ""))
        if args.action == "web":
            with contextlib.closing(serve(client, args.port)) as server:
                print(f"http://127.0.0.1:{server.server_port}/", flush=True)
                server.serve_forever()
            return
        if args.action == "restore":
            if (
                input(
                    f"Restore {args.track or 'the entire catalog'} to revision {args.revision}? Type restore: "
                )
                != "restore"
            ):
                return
            result = client.restore(args.revision, args.track)
        elif args.action == "tracks":
            result = client.read()["state"]
        elif args.action == "tag":
            result = client.tag(args.id, args.field, args.value)
        elif args.action == "sync":
            result = interactive(client)
        else:
            result = getattr(client, args.action)()
        if result is not None:
            print(json.dumps(result, indent=2))
    except ERRORS as exc:
        parser.error(str(exc))
    except (KeyboardInterrupt, EOFError):
        sys.exit("Cancelled. Check status before continuing.")


if __name__ == "__main__":
    main()
