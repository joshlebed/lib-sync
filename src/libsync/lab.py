"""Start two private, throwaway clients and a throwaway server for manual review."""

import io
import math
import secrets
import struct
import tempfile
import threading
import wave
from contextlib import ExitStack, contextmanager
from pathlib import Path

from mutagen.id3 import APIC, TALB, TIT2, TPE1
from mutagen.wave import WAVE
from PIL import Image, ImageDraw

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


# Generated fixtures only. A small repeating phrase keeps the browser tests offline.
def sample_track(path, index):
    title, artist, colors, base = [
        ("Drift", "Mira Vale", ("#301650", "#f57a91", "#ffdb93"), 110),
        ("Sunroom (Extended)", "Lumen Park", ("#ffad47", "#ffe584", "#a33320"), 147),
        ("Café Azul", "Isla Norte", ("#042d57", "#1796bb", "#94f3cc"), 98),
        ("Orbit", "Kestrel FM", ("#071f34", "#77c8ff", "#9674fd"), 131),
        ("Paper Sky", "Vera Tide", ("#084846", "#abdfb2", "#ffede7"), 165),
    ][index]
    image = Image.new("RGB", (360, 360), colors[0])
    draw = ImageDraw.Draw(image)
    if index in (0, 2, 4):
        draw.ellipse((104, 44, 256, 196), fill=colors[2])
        for i in range(24):
            points = [(x, 160 + 10 * i + 40 * math.sin(x / 69 + index + i / 9)) for x in range(361)]
            draw.polygon(points + [(360, 360), (0, 360)], fill=colors[0])
            draw.line(points, fill=colors[1], width=4)
    elif index == 1:
        for i in range(12):
            d = 13 * i
            draw.rounded_rectangle(
                (d, 15 + d, 360 - d, 460), radius=180 - d, fill=colors[(i + 1) % 3]
            )
    else:
        for i in range(12):
            draw.ellipse(
                (10 + i * 9, 110 - i * 8, 350 - i * 9, 250 + i * 8),
                outline=colors[1 + i % 2],
                width=3,
            )
        draw.ellipse((144, 144, 216, 216), fill=colors[2])
    cover = io.BytesIO()
    image.save(cover, "JPEG", quality=90)
    rate = 22050
    phrase = bytearray()
    for n in range(rate * 2):
        t = n / rate
        beat = t % 0.5
        step = int(t * 4)
        phase = t % 0.25
        pitch = base * 2 ** ((0, 7, 12, 15, 19, 12, 7, 10)[(step + index) % 8] / 12)
        kick = math.sin(math.tau * (52 * beat - 2 * math.exp(-40 * beat))) * math.exp(-13 * beat)
        bass = math.sin(math.tau * base * beat) * math.sin(math.tau * beat)
        note = math.sin(math.tau * 2 * pitch * phase) * math.exp(-11 * phase) * min(1, phase * 500)
        phrase.extend(
            struct.pack("<h", int((kick * 4800 + bass * 2300 + note * 3400) * min(1, beat * 800)))
        )
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", ""))
        wav.writeframes(phrase * 8)
    audio = WAVE(path)
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=title))
    audio.tags.add(TPE1(encoding=3, text=artist))
    audio.tags.add(TALB(encoding=3, text=title.split(" (")[0] + " EP"))
    audio.tags.add(APIC(encoding=3, mime="image/jpeg", type=3, data=cover.getvalue()))
    audio.save()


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
        for index, name in enumerate(["Drift", "Sunroom", "Café Azul"]):
            sample_track(a.music / (name + ".wav"), index)
        publish(a)
        publish(b)
        uid = next(k for k, t in hub.state()["tracks"].items() if t["name"] == "Drift.wav")
        a.tag(uid, "Energy", "Warm-up")
        b.tag(uid, "Energy", "Peak")
        sample_track(b.music / "Orbit.wav", 3)
        publish(b)
        sample_track(a.music / "Paper Sky.wav", 4)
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
