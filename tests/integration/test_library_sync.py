"""End-to-end, disposable library. No real home, database, provider or recordings."""

import contextlib
import os
import secrets
import shutil
import subprocess
import sys
import threading
import wave

import pytest
import requests

from libsync.client import Client, initialize
from libsync.desk import serve
from libsync.hub import Hub, make_server


@contextlib.contextmanager
def running(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def song(path, seed):
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, 44100, 0, "NONE", ""))
        w.writeframes(bytes([seed, 0]) * 44100)


@pytest.fixture
def lab(tmp_path, monkeypatch):
    # Only explicitly generated paths are used, never the configured hub, music or user directory.
    token = secrets.token_hex(32)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LIBSYNC_HUB_TOKEN", token)
    monkeypatch.delenv("LIBSYNC_HUB_DSN", raising=False)
    hub = Hub(tmp_path / "server")
    with running(make_server(hub, token)) as port:
        users = []
        for name in ("Jade", "Indigo"):
            home = tmp_path / name
            home.mkdir()
            initialize(home / "Workspace", name, port)
            users.append(Client(home / "Workspace", token))
        yield hub, *users


def sync(client, side=None):
    preview = client.preview()
    return client.apply(preview["token"], {i["id"]: i["default"] or side for i in preview["items"]})


def seed(a, b):
    song(a.music / "Hôtel.wav", 3)
    song(a.music / "Studio.wav", 8)
    sync(a)
    sync(b)
    return next(k for k, t in a.read()["state"]["tracks"].items() if t["name"] == "Hôtel.wav")


def test_two_laptops_recover_history(lab, tmp_path):
    hub, a, b = lab
    uid = seed(a, b)
    a.tag(uid, "genre", "House")
    b.tag(uid, "mood", "Night")
    sync(a)
    sync(b)
    assert hub.state()["tracks"][uid]["tags"] == {"genre": "House", "mood": "Night"}
    a.tag(uid, "genre", "Deep")
    b.tag(uid, "genre", "Tech")
    sync(a)
    assert b.preview()["items"][0]["kind"] == "conflict"
    sync(b, "local")
    sync(a)
    assert hub.state()["tracks"][uid]["tags"]["genre"] == "Tech"
    (a.music / "Hôtel.wav").rename(a.music / "Renamed.wav")
    sync(a, "local")
    sync(b, "server")
    assert hub.state()["tracks"][uid]["name"] == "Renamed.wav"
    before = hub.state()["revision"]
    song(b.music / "Renamed.wav", 73)
    sync(b, "local")
    sync(a, "server")
    a.restore(before, uid)
    sync(b, "server")
    assert (a.music / "Renamed.wav").read_bytes() == (b.music / "Renamed.wav").read_bytes()
    (b.music / "Renamed.wav").unlink()
    sync(b, "local")
    sync(a, "server")
    assert not (a.music / "Renamed.wav").exists()
    a.restore(before)
    assert (a.music / "Renamed.wav").is_file()
    sync(b)
    for user in (a, b):
        dest = tmp_path / ("recovery-" + user.root.parent.name)
        shutil.copytree(user.root / "blobs", dest / "blobs")
        fresh = Hub(dest)
        fresh.restore(user.root / "backups" / "catalog.json.gz")
        assert fresh.state() == hub.state()
        assert fresh.history() == hub.history()


def test_stale_preview_and_disconnect(lab, monkeypatch):
    hub, a, b = lab
    seed(a, b)
    preview = a.preview()
    song(a.music / "New.wav", 4)
    with pytest.raises(ValueError, match="changed"):
        a.apply(preview["token"], {})
    original = a.request

    def disconnect(method, path, **kw):
        if path == "/commit":
            original(method, path, **kw)
            raise ConnectionError("reply lost")
        return original(method, path, **kw)

    monkeypatch.setattr(a, "request", disconnect)
    with pytest.raises(ConnectionError):
        sync(a)
    assert a.status()["pending"]
    monkeypatch.setattr(a, "request", original)
    revision = hub.state()["revision"]
    a.resume()
    assert hub.state()["revision"] == revision
    assert not a.status()["pending"]
    assert a.preview()["items"] == []


def test_before_commit_disconnect(lab, monkeypatch):
    hub, a, b = lab
    seed(a, b)
    request = a.request

    def cut(method, path, **kw):
        if path == "/commit":
            raise ConnectionError()
        return request(method, path, **kw)

    song(a.music / "Fresh.wav", 7)
    monkeypatch.setattr(a, "request", cut)
    with pytest.raises(ConnectionError):
        sync(a)
    song(a.music / "Fresh.wav", 8)
    monkeypatch.setattr(a, "request", request)
    with pytest.raises(ValueError, match="changed"):
        a.resume()
    assert not a.status()["pending"]
    assert len(hub.state()["tracks"]) == 2


def test_interrupt_install(lab, monkeypatch):
    _, a, b = lab
    seed(a, b)
    song(a.music / "Studio.wav", 63)
    sync(a, "local")
    with monkeypatch.context() as patch:
        real_link = os.link

        def full(src, dst):
            if dst == b.music / "Studio.wav":
                raise OSError("disk full")
            return real_link(src, dst)

        patch.setattr(os, "link", full)
        with pytest.raises(OSError, match="disk full"):
            sync(b, "server")
    assert b.status()["pending"]
    assert list((b.root / "history").glob("*/Studio.wav"))
    b.resume()
    assert (a.music / "Studio.wav").read_bytes() == (b.music / "Studio.wav").read_bytes()


def test_web_and_cli(lab):
    hub, a, b = lab
    song(a.music / "Song.wav", 2)
    with running(serve(a)) as port:
        url = f"http://127.0.0.1:{port}"
        with requests.Session() as s:
            s.trust_env = False
            assert s.get(url).ok
            assert s.post(url + "/api/preview", json={}).status_code == 403
            s.headers["X-libsync"] = "1"
            review = s.post(url + "/api/preview", json={}).json()
            assert not hub.state()["tracks"]
            body = {
                "token": review["token"],
                "decisions": {i["id"]: i["default"] for i in review["items"]},
            }
            assert s.post(url + "/api/apply", json=body).json()["tracks"] == 1
            assert s.post(url + "/api/apply", json=body).status_code == 409
    result = subprocess.run(
        [sys.executable, "-m", "libsync", "library", str(b.root), "sync"],
        input="sync\n",
        text=True,
        capture_output=True,
        check=True,
        env={"HOME": str(b.root.parent), "LIBSYNC_HUB_TOKEN": b.token, "PATH": os.defpath},
    )
    assert not (b.root.parent / ".libsync").exists()
    assert "Reviewed 1 changes" in result.stdout
    assert (b.music / "Song.wav").read_bytes() == (a.music / "Song.wav").read_bytes()


def test_no_adoption_or_silent_wipe(lab):
    _, a, b = lab
    seed(a, b)
    with pytest.raises(FileExistsError):
        initialize(a.root, "new", 8787)
    for p in b.music.iterdir():
        p.unlink()
    with pytest.raises(ValueError):
        b.preview()
    assert len(list(a.music.iterdir())) == 2


def test_different_history_rejected_before_write(lab, monkeypatch):
    hub, a, b = lab
    uid = seed(a, b)
    a.tag(uid, "mood", "Quiet")
    sync(a)
    sync(b)
    a.tag(uid, "mood", "Fast")
    sync(a)
    request = b.request

    def fork(method, path, **kwargs):
        assert method == "GET"
        reply = request(method, path, **kwargs)
        if path == "/state/2":
            data = reply.json()
            data["tracks"][uid]["tags"] = {"mood": "Incorrect"}
            reply.json = lambda: data
        return reply

    monkeypatch.setattr(b, "request", fork)
    with pytest.raises(ValueError, match="Divergent"):
        b.preview()
    assert not b.status()["pending"]
    assert hub.state()["revision"] == 3


def test_status_and_tag_edit_are_offline(lab, monkeypatch):
    _, a, b = lab
    uid = seed(a, b)

    def offline(*args, **kwargs):
        raise AssertionError("Unexpected request")

    monkeypatch.setattr(requests.Session, "request", offline)
    a.tag(uid, "energy", "2")
    assert a.read()["tags"][uid]["energy"] == "2"
    assert a.status()["tracks"] == 2


def test_concurrent_sync_lock(lab):
    _, a, _ = lab
    with a.locked(), pytest.raises(BlockingIOError):
        a.preview()


def test_interrupted_download_keeps_workspace_and_backup(lab, monkeypatch):
    _, a, b = lab
    seed(a, b)
    original = b.request
    backup = b.root / "backups" / "catalog.json.gz"
    old = backup.read_bytes()
    blobs = set((b.root / "blobs").iterdir())
    song(a.music / "New.wav", 51)
    sync(a)

    def truncated(method, path, **kw):
        response = original(method, path, **kw)
        if path.startswith("/blobs/"):

            def blocks(size):
                yield b"partial"
                raise ConnectionError("transfer stopped")

            response.iter_content = blocks
        return response

    monkeypatch.setattr(b, "request", truncated)
    with pytest.raises(ConnectionError):
        sync(b)
    assert backup.read_bytes() == old
    assert not b.status()["pending"]
    assert not (b.music / "New.wav").exists()
    assert set((b.root / "blobs").iterdir()) == blobs
    monkeypatch.setattr(b, "request", original)
    sync(b)
    assert (b.music / "New.wav").read_bytes() == (a.music / "New.wav").read_bytes()


def test_listen_without_sync(lab, tmp_path):
    hub, a, b = lab
    song(a.music / "Remote.wav", 4)
    sync(a)
    local = b.music / "Local.wav"
    song(local, 2)
    before = hub.state()
    with running(serve(b)) as port, requests.Session() as s:
        s.trust_env = False
        url = f"http://127.0.0.1:{port}"
        s.headers["X-libsync"] = "1"
        listing = s.post(url + "/api/library", json={}).json()
        assert [track["name"] for track in listing] == ["Local.wav"]
        assert not listing[0].get("cover")
        review = s.post(url + "/api/preview", json={}).json()
        for item in review["items"]:
            endpoint = url + "/audio/" + item["audio"]
            source = local if item["source"] == "Laptop" else a.music / "Remote.wav"
            data = source.read_bytes()
            part = s.get(endpoint, headers={"Range": "bytes=0-1"})
            assert part.status_code == 206
            assert part.headers["Content-Range"] == f"bytes 0-1/{len(data)}"
            assert part.content == b"RI"
            assert s.get(endpoint, headers={"Range": "bytes=-10"}).content == data[-10:]
            assert s.get(endpoint, headers={"Range": "bytes=999999-"}).status_code == 416
            assert s.get(endpoint, headers={"Origin": "https://example.org"}).status_code == 403
            assert s.get(endpoint).content == data
        assert hub.state() == before
        assert not (b.music / "Remote.wav").exists()
        assert not list((b.root / "blobs").iterdir())
        local.rename(tmp_path / "copy.wav")
        local.symlink_to(tmp_path / "copy.wav")
        assert s.get(url + "/audio/" + listing[0]["audio"]).status_code == 409
