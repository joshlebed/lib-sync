"""The browser never gets a bearer token, filesystem access or a sync endpoint."""

import hashlib
import io
import threading
from contextlib import contextmanager
from uuid import uuid4

import pytest
import requests

from libsync import catalog, viewer
from libsync.hub import Hub
from libsync.shell import bundle

HOST = "music.invalid:8788"
OWNER = "listener@example.invalid"
ORIGIN = "https://" + HOST
IDENTITY = {"Host": HOST, "Tailscale-User-Login": OWNER}


@contextmanager
def running(server):
    with server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()


@pytest.fixture()
def source(tmp_path):
    hub = Hub(tmp_path)
    data = b"synthetic media"
    digest = hashlib.sha256(data).hexdigest()
    hub.upload(digest, io.BytesIO(data), len(data))
    uid = str(uuid4())
    hub.commit(
        {
            **hub.state(),
            "tracks": {uid: dict(name="fixture.mp3", sha256=digest, tags={"title": "Example"})},
            "device": "lab",
        }
    )
    (tmp_path / "backups").mkdir()
    with (tmp_path / "backups/catalog.json.gz").open("wb") as out:
        hub.backup(out)
    return hub, uid, digest


def test_private_browser_surface(source):
    hub, uid, digest = source
    with running(catalog.browser_server(hub, HOST, OWNER)) as url:
        for headers in [
            {},
            {"Host": HOST},
            {**IDENTITY, "Tailscale-User-Login": "another"},
            {**IDENTITY, "Origin": "https://other.invalid"},
        ]:
            assert requests.get(url + "/catalog", headers=headers).status_code == 403
        for path in ["/state", "/backup", "/commit", "/ui", "/snapshot", "/blobs/" + digest]:
            assert requests.get(url + path, headers=IDENTITY).status_code == 404
        page = requests.get(url, headers=IDENTITY)
        assert page.content == bundle()[0] and page.headers["X-Libsync-Release"] == bundle()[1]
        assert b"function playlistTree" in page.content and b'src="/tree.js"' not in page.content
        assert requests.get(url + "/worker.js", headers=IDENTITY).status_code == 200
        assert requests.get(url + "/catalog", headers=IDENTITY).json()["revision"] == 1
        assert (
            requests.get(url + "/play/" + uid, headers={**IDENTITY, "Range": "bytes=0-2"}).content
            == b"syn"
        )
        mutation = dict(ids=[uid], changes={"genre": "test"}, revision=1)
        headers = {**IDENTITY, "X-libsync": "1"}
        assert requests.post(url + "/edit", headers=headers, json=mutation).status_code == 403
        assert (
            requests.post(
                url + "/edit", headers={**headers, "Origin": ORIGIN}, json=mutation
            ).json()["revision"]
            == 2
        )
        assert requests.get(url + "/history", headers=IDENTITY).json()[0]["revision"] == 2
        assert (
            requests.post(
                url + "/commit", headers={**headers, "Origin": ORIGIN}, json={}
            ).status_code
            == 404
        )


def test_local_bridge_is_read_only_and_digest_bound(source):
    hub, uid, digest = source
    gateway = viewer.serve(1, "fixture", cache=hub.blobs, web_origin=ORIGIN)
    with running(gateway) as url:
        headers = {"Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"}
        assert (
            requests.get(url + "/snapshot", headers={"Origin": "https://other.invalid"}).status_code
            == 403
        )
        opt = requests.options(url + "/snapshot", headers=headers)
        assert opt.headers["Access-Control-Allow-Origin"] == ORIGIN
        assert requests.get(url + "/snapshot", headers=headers).json()["offline"]
        assert requests.get(url + "/saved-history", headers=headers).json()[0]["revision"] == 1
        assert requests.post(url + "/edit", headers=headers, json={}).status_code == 403
        for path in ["/", "/catalog", "/state", f"/play/{uid}", f"/play/{uid}/{'0' * 64}"]:
            assert requests.get(url + path, headers=headers).status_code == 404
        r = requests.get(url + f"/play/{uid}/{digest}", headers={**headers, "Range": "bytes=0-2"})
        assert (
            r.status_code == 206
            and r.content == b"syn"
            and r.headers["Access-Control-Allow-Origin"] == ORIGIN
        )


def test_cache_replacement_and_offline_launch(source):
    hub, _, _ = source
    with running(catalog.serve(hub, "token")) as url:
        with viewer.serve(int(url.rsplit(":", 1)[1]), "token", cache=hub.blobs) as gateway:
            path = hub.root / "ui.html"
            path.write_bytes(b"previous")
            gateway.token = "wrong"
            viewer.refresh_shell(gateway)
            assert path.read_bytes() == b"previous"
            gateway.token = "token"
            viewer.refresh_shell(gateway)
            assert path.read_bytes() == bundle()[0]
            stamp = path.stat().st_mtime_ns
            viewer.refresh_shell(gateway)
            assert path.stat().st_mtime_ns == stamp
            viewer.open_snapshot(gateway, hub.root)
            assert viewer.saved_shell(gateway) == bundle()[0]
