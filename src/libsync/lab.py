"""Start two private, throwaway clients and a throwaway server for manual review."""

import math
import secrets
import struct
import tempfile
import threading
import wave
from contextlib import ExitStack, contextmanager
from pathlib import Path

from libsync.client import Client, initialize
from libsync.desk import serve
from libsync.hub import Hub, make_server


@contextmanager
def running(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def tone(path, frequency):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 44100, 0, "NONE", ""))
        wav.writeframes(
            b"".join(
                struct.pack("<h", int(1500 * math.sin(i * frequency * math.tau / 44100)))
                for i in range(44100)
            )
        )


def publish(client):
    preview = client.preview()
    if not all(row["default"] for row in preview["items"]):
        raise ValueError("Unexpected fixture conflict")
    client.apply(preview["token"], {row["id"]: row["default"] for row in preview["items"]})


@contextmanager
def laboratory(dsn=None):
    """Use only newly generated audio. Never adopt a pre-existing folder or connection."""
    with tempfile.TemporaryDirectory(prefix="libsync-demo-") as directory, ExitStack() as stack:
        root = Path(directory)
        token = secrets.token_hex()
        hub = Hub(root / "Hub", dsn)
        port = stack.enter_context(running(make_server(hub, token)))
        users = []
        for name in ("Jade", "Indigo"):
            home = root / name
            home.mkdir()
            workspace = home / "Library"
            initialize(workspace, "Test · " + name, port)
            users.append(Client(workspace, token))
        a, b = users
        for hz, name in [(220, "Drift"), (330, "Sunroom"), (440, "Café Azul")]:
            tone(a.music / (name + ".wav"), hz)
        publish(a)
        publish(b)
        uid = next(k for k, t in hub.state()["tracks"].items() if t["name"] == "Drift.wav")
        a.tag(uid, "Energy", "Warm-up")
        b.tag(uid, "Energy", "Peak")
        tone(b.music / "Orbit.wav", 550)
        publish(b)
        tone(a.music / "Paper Sky.wav", 660)
        (a.music / "Sunroom.wav").rename(a.music / "Sunroom (Extended).wav")
        urls = [f"http://127.0.0.1:{stack.enter_context(running(serve(user)))}/" for user in users]
        yield hub, users, urls


def main():
    try:
        with laboratory() as (_, _, urls):
            print("Disposable test library. All test data disappears on exit.")
            for name, url in zip(("Jade", "Indigo"), urls, strict=True):
                print(name, url, flush=True)
            threading.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
