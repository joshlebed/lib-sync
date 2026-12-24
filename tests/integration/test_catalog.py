"""Browser gateway + real API over loopback. All stores are disposable."""

import hashlib
import io
import os
import threading
from uuid import uuid4

import pytest
import requests

from libsync import catalog, viewer
from libsync.hub import Hub


@pytest.fixture()
def library(tmp_path):
    hub = Hub(tmp_path)
    data = b"test media"
    digest = hashlib.sha256(data).hexdigest()
    hub.upload(digest, io.BytesIO(data), len(data))
    tracks = {
        str(uuid4()): dict(name=name + ".mp3", sha256=digest, tags={"title": name, **tags})
        for name, tags in [("First", {}), ("Second", {}), ("Pending", {"review": "pending"})]
    }
    hub.commit({**hub.state(), "tracks": tracks, "device": "test"})
    with catalog.serve(hub, "secret") as api, viewer.serve(api.server_port, "secret") as web:
        for server in (api, web):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield hub, f"http://127.0.0.1:{web.server_port}", f"http://127.0.0.1:{api.server_port}"
        finally:
            web.shutdown()
            api.shutdown()


def test_gateway(library):
    hub, url, api = library
    assert requests.get(api + "/catalog").status_code == 401
    assert requests.get(url + "/state").status_code == 404
    assert requests.get(url + "/catalog", headers={"Host": "other"}).status_code == 403
    a, b, c = requests.get(url + "/catalog").json()["tracks"]
    r = requests.get(url + "/play/" + a, headers={"Range": "bytes=0-3"})
    assert (
        r.status_code == 206 and r.content == b"test" and r.headers["Content-Type"] == "audio/mpeg"
    )
    assert requests.get(url + "/cover/" + b).status_code == 204
    payload = {"revision": 1, "ids": [a, b], "changes": {"labels": "slow"}}
    headers = {"X-libsync": "1"}
    assert requests.post(url + "/edit", json=payload).status_code == 400
    assert (
        requests.post(
            url + "/edit", json=payload, headers={**headers, "Origin": "https://other.invalid"}
        ).status_code
        == 403
    )

    def post(**options):
        return requests.post(url + "/edit", headers=headers, json={**payload, **options})

    assert post(changes={"spotify": "wrong"}).status_code == 400
    assert post(changes={"review": "dismissed"}).status_code == 400
    assert post().json() == {"revision": 2}
    assert post().status_code == 409
    assert post(revision=2, ids=[c], changes={"review": "approved"}).json() == {"revision": 3}
    assert "labels" not in hub.state(1)["tracks"][a]["tags"]
    assert requests.get(url + "/catalog").json()["tracks"][b]["tags"]["labels"] == "slow"
    assert requests.get(url + "/history").json()[0]["revision"] == 3


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_gateway_browser(library):
    from playwright.sync_api import expect, sync_playwright

    hub, url, _ = library
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        page = browser.new_page()
        page.goto(url)
        rows = page.locator(".track")
        expect(rows).to_have_count(2)
        rows.first.focus()
        page.keyboard.press("Shift+ArrowDown")
        page.keyboard.press("e")
        page.locator('[name="labels"]').fill("new label", timeout=3000)
        page.keyboard.press("Control+Enter")
        expect(page.locator("#revision")).to_have_text("Revision 2")
        assert (
            sum(t["tags"].get("labels") == "new label" for t in hub.state()["tracks"].values()) == 2
        )
        browser.close()


def test_cached_playback_after_disconnect(library, tmp_path):
    hub, _, api = library
    uid, track = next(iter(hub.state()["tracks"].items()))
    with viewer.serve(int(api.rsplit(":", 1)[1]), "secret", cache=tmp_path / "blobs") as web:
        threading.Thread(target=web.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{web.server_port}"
        try:
            assert requests.get(url + "/catalog").json()["tracks"][uid]["sha256"] == track["sha256"]
            web.base = "http://127.0.0.1:0"
            r = requests.get(url + "/play/" + uid, headers={"Range": "bytes=5-"})
            assert r.status_code == 206 and r.content == b"media"
            assert r.headers["Content-Range"] == "bytes 5-9/10"
            assert (
                requests.get(url + "/play/" + uid, headers={"Range": "bytes=100-"}).status_code
                == 416
            )
            assert requests.get(url + "/cover/" + uid).status_code == 204
            assert requests.get(url + "/play/" + str(uuid4())).status_code == 502
        finally:
            web.shutdown()


def test_imported_labels_are_independent_and_bulk_edits_preserve_differences(library):
    hub, url, _ = library
    state = hub.state()
    a, b, _ = state["tracks"]
    original = " /* disco / House */"
    state["tracks"][a]["tags"]["comments"] = original
    state["tracks"][b]["tags"]["labels"] = "deep"
    hub.commit({**state, "device": "fixture"})
    assert requests.get(url + "/catalog").json()["tracks"][a]["tags"]["labels"] == "disco, House"

    def change(**values):
        return requests.post(
            url + "/edit",
            headers={"X-libsync": "1"},
            json={"ids": [a, b], "revision": hub.state()["revision"], "changes": values},
        )

    assert change(add_labels="house, pop").json()["labels"] == {
        a: "disco, House, pop",
        b: "deep, house, pop",
    }
    assert change(remove_labels="POP").json()["labels"] == {a: "disco, House", b: "deep, house"}
    assert hub.state()["tracks"][a]["tags"]["comments"] == original
    assert change(labels="duplicate", add_labels="bad").status_code == 400


def test_offline_snapshot_never_posts_to_hub(library, tmp_path):
    hub, _, api = library
    (tmp_path / "backups").mkdir()
    with (tmp_path / "backups" / "catalog.json.gz").open("wb") as stream:
        hub.backup(stream)
    with viewer.serve(int(api.rsplit(":", 1)[1]), "secret", cache=tmp_path / "blobs") as web:
        viewer.open_snapshot(web, tmp_path)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{web.server_port}"
        try:
            data = requests.get(url + "/catalog").json()
            assert data["offline"] and data["revision"] == 1
            uid = next(iter(data["tracks"]))
            assert requests.get(url + "/play/" + uid).content == b"test media"
            assert requests.get(url + "/history").json()[0]["revision"] == 1
            r = requests.post(
                url + "/edit",
                headers={"X-libsync": "1"},
                json={"ids": [uid], "revision": 1, "changes": {"rating": "4"}},
            )
            assert r.status_code == 403 and hub.state()["revision"] == 1
        finally:
            web.shutdown()
