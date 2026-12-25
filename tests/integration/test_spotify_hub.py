"""No Spotify traffic, desktop caches, real accounts, or real music."""

import hashlib
import io
import json
import os
import threading
import time
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
import requests

from libsync import catalog
from libsync import spotify_read as api
from libsync.hub import Hub, Problem
from libsync.spotify_cache import TTL, Spotify
from libsync.spotify_compare import LEGACY_NAME, REMOTE_ID, playlist_links

HOST = "library.invalid:8788"
ORIGIN = "https://" + HOST
AUTH = {"Host": HOST, "Tailscale-User-Login": "listener", "Origin": ORIGIN, "X-libsync": "1"}
A, B, C = [x * 22 for x in "ABC"]
URI = "spotify:track:"
FIRST = URI + "x" * 22
SECOND = URI + "y" * 22
THIRD = URI + "z" * 22


def index():
    return dict(
        playlists=[
            dict(parts=["Crates", name], path="Crates / " + name, ids=[])
            for name in ("Morning", "Night", "Other")
        ],
        playlist_mappings=[
            {LEGACY_NAME: name, REMOTE_ID: pid} for name, pid in [("Morning", A), ("Night", B)]
        ],
    )


def library(tmp_path, dsn=None):
    hub = Hub(tmp_path, dsn)
    digest = hashlib.sha256(b"x").hexdigest()
    hub.upload(digest, io.BytesIO(b"x"), 1)
    tracks = {}
    for i, tags in enumerate(
        [
            {"title": "Test", "spotify": FIRST},
            {"spotify": FIRST},
            {"title": "Guess (Club Mix)", "review": "pending"},
            {"title": "Wanted", "spotify": "libsync:NOT_ON_SPOTIFY"},
        ]
    ):
        tracks[str(uuid4())] = dict(name=f"file{i}.mp3", sha256=digest, tags=tags)
    hub.commit({**hub.state(), "tracks": tracks, "device": "fixture"})
    data = index()
    data["playlists"][0]["ids"] = [next(iter(tracks))]
    (hub.root / "catalog.json").write_text(json.dumps(data))
    return hub


def entry(uri, name):
    return {"item": dict(name=name, uri=uri, type="track", artists=[dict(name="Sample")])}


@pytest.fixture
def fake(monkeypatch):
    calls = []

    def request(url, *, token=None, form=None):
        calls.append(url)
        if url == api.ACCOUNTS + "/api/token":
            assert form["client_id"] == "app"
            if "code" in form:
                assert form["redirect_uri"] == ORIGIN + "/spotify/callback"
                assert form["code_verifier"] and form["code"] == "fixture"
            return dict(access_token="hidden-secret", refresh_token="rotated", scope=api.SCOPE)
        assert token == "hidden-secret" and form is None
        if url == api.API + "/me":
            return {"id": "viewer", "account_id": "user1"}
        path = urlsplit(url).path
        if path == "/v1/me/playlists":
            items = [dict(id=p, owner=dict(id="viewer"), snapshot_id="v1") for p in (A, B, C)]
        elif path in [f"/v1/playlists/{p}/items" for p in [A, B]]:
            items = [
                entry(FIRST, "Test"),
                entry(SECOND, "Wanted"),
                entry(SECOND, "Wanted"),
                entry(THIRD, "Guess"),
                None,
                {"item": {"type": "episode"}},
                {"is_local": True},
            ]
        elif path in [f"/v1/playlists/{p}" for p in [A, B]]:
            return dict(snapshot_id="v1")
        else:
            raise AssertionError(path)
        return dict(total=len(items), items=items, offset=0, next=None)

    monkeypatch.setattr(api, "_request", request)
    return calls


def login(sp):
    url, cookie = sp.begin()
    params = parse_qs(urlsplit(url).query)
    assert params["scope"] == ["playlist-read-private"] and params["code_challenge_method"] == [
        "S256"
    ]
    state = params["state"][0]
    with pytest.raises(Problem):
        sp.authorize(state, "different-browser", "fixture")
    sp.authorize(state, cookie, "fixture")
    with pytest.raises(Problem):
        sp.authorize(state, cookie, "fixture")


def finish(sp):
    deadline = time.monotonic() + 10
    while sp.status(results=False)["job"].get("running"):
        assert time.monotonic() < deadline
        time.sleep(0.025)
    return sp.status()


def test_links_and_partial_pages():
    data = index()
    data["playlists"].append(dict(parts=["Else", "Morning"], ids=[]))
    links, issues = playlist_links(data)
    assert list(links) == [B] and len(issues) == 2
    paths = []

    def page(path):
        paths.append(path)
        return dict(
            total=2,
            offset=len(paths) - 1,
            items=[1],
            next="https://else.invalid" if len(paths) == 1 else None,
        )

    assert list(api.pages(page, "/x")) == [1, 1]
    assert paths == ["/x?limit=50&offset=0", "/x?limit=50&offset=1"]
    with pytest.raises(api.SpotifyError):
        list(api.pages(lambda _: dict(total=2, offset=0, items=[1], next=None), "/x"))


def test_cache_refresh_and_matching(tmp_path, fake, monkeypatch):
    hub = library(tmp_path)
    sp = Spotify(hub, HOST, "app")
    login(sp)
    assert sp.status()["rows"] == [] and len(fake) == 2
    job = sp.start([A, B])
    assert job == sp.start([A, B])
    result = finish(sp)
    assert result["job"]["changed"] == 2 and result["job"]["checked"] == 2
    assert not any(C in url for url in fake)
    rows = {r["group"]: r for r in result["rows"]}
    assert rows["find"]["sources"] == {A: [2, 3], B: [2, 3]}
    assert rows["owned"]["gaps"] == [B] and len(rows["owned"]["candidates"]) == 2
    assert rows["review"]["candidates"] == ["file2.mp3"]
    assert result["lists"][0]["skipped"] == {"Local file": 1, "Unavailable": 1, "Other media": 1}
    assert "hidden-secret" not in json.dumps(result)
    assert hub.state()["revision"] == 1
    before = len(fake)
    sp.start([A, B])
    assert finish(sp)["job"]["reused"] == 2
    assert len(fake) == before + 1
    # Edited membership is never inferred from an incomplete page.
    monkeypatch.setattr(api.Reader, "playlists", lambda *_: {A: "v2"})
    sp.start([A, B], A)
    result = finish(sp)
    assert result["job"]["message"] and result["lists"][0]["error"]
    assert result["rows"] == list(rows.values())
    with sp.edit() as (db, _):
        db.execute("UPDATE spotify_snapshots SET fetched=?", (int(time.time()) - TTL,))
    assert sp.status()["rows"] == []


def test_quota_restart_and_disconnect(tmp_path, fake, monkeypatch):
    hub = library(tmp_path)
    sp = Spotify(hub, HOST, "app")
    login(sp)

    def blocked(*args):
        raise api.SpotifyError("Quota", status=429, retry_at=time.time() + 500)

    monkeypatch.setattr(api.Reader, "playlists", blocked)
    sp.start([A])
    assert finish(sp)["retry"] > time.time()
    sp = Spotify(hub, HOST, "app")
    with pytest.raises(Problem) as err:
        sp.start([A])
    assert err.value.status == 429
    with sp.edit() as (_, state):
        state["retry"] = 0
        state["job"]["running"] = True
    sp = Spotify(hub, HOST, "app")
    assert not sp.status()["job"]["running"]
    assert len(fake) == 2
    started, release, done = threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(api.Reader, "playlists", lambda *_: {A: "v1"})

    def delayed(*args):
        started.set()
        release.wait(3)
        return []

    monkeypatch.setattr(api.Reader, "tracks", delayed)
    run = sp.run

    def checked(*args):
        try:
            run(*args)
        finally:
            done.set()

    monkeypatch.setattr(sp, "run", checked)
    sp.start([A])
    assert started.wait(3)
    sp.disconnect()
    release.set()
    assert done.wait(3)
    result = sp.status()
    assert not result["name"] and not result["lists"][0]["fetched"]


@contextmanager
def gateway(hub):
    with catalog.browser_server(hub, HOST, "listener", spotify_id="app") as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", server.spotify
        finally:
            server.shutdown()


def test_callback_and_access(tmp_path, fake):
    hub = library(tmp_path)
    with gateway(hub) as (url, sp):
        start = url + "/spotify/connect"
        assert requests.post(start, json={}).status_code == 403
        assert (
            requests.post(
                start, headers={**AUTH, "Origin": "https://other.invalid"}, json={}
            ).status_code
            == 403
        )
        response = requests.post(start, headers=AUTH, json={})
        cookie = response.headers["Set-Cookie"]
        assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Lax" in cookie
        state = parse_qs(urlsplit(response.json()["url"]).query)["state"][0]
        callback = url + "/spotify/callback?state=" + state + "&code=fixture"
        assert requests.get(callback, headers=AUTH).status_code == 403
        response = requests.get(
            callback, headers={**AUTH, "Cookie": cookie.split(";")[0]}, allow_redirects=False
        )
        assert response.status_code == 303 and response.headers["Location"] == "/#spotify"
        assert len(fake) == 2
        assert requests.get(url + "/spotify/results", headers=AUTH).json()["name"] == "viewer"
        assert (
            requests.post(url + "/spotify/sync", headers=AUTH, json={"selected": [C]}).status_code
            == 400
        )
        assert requests.post(url + "/spotify/disconnect", headers=AUTH, json={}).ok
        assert not sp.status()["name"]


@pytest.mark.skipif(
    os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser and disposable PostgreSQL"
)
def test_spotify_browser(tmp_path, fake):
    from playwright.sync_api import expect, sync_playwright
    from test_sync_browser import cluster

    with cluster() as dsn, gateway(library(tmp_path, dsn)) as (url, sp), sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        errors = []

        def route(r):
            req = r.request
            if not req.url.startswith(ORIGIN + "/"):
                r.abort()
                return
            headers = {"Host": HOST, "Tailscale-User-Login": "listener"}
            headers.update(
                {
                    k: v
                    for k, v in req.headers.items()
                    if k in ("origin", "x-libsync", "content-type")
                }
            )
            res = requests.request(
                req.method, url + req.url[len(ORIGIN) :], headers=headers, data=req.post_data
            )
            r.fulfill(
                status=res.status_code, body=res.content, content_type=res.headers["Content-Type"]
            )

        def visit(width):
            p = browser.new_page(viewport=dict(width=width, height=770), service_workers="block")
            p.set_default_timeout(5000)
            p.on("pageerror", lambda err: errors.append(str(err)))
            p.route("**/*", route)
            p.goto(ORIGIN + "/#spotify")
            return p

        page = visit(1230)
        expect(page.locator("#spAction")).to_have_text("Connect Spotify")
        assert not fake
        login(sp)
        page.locator("#spReload").click()
        expect(page.locator("#spAction")).to_have_text("Sync Spotify")
        page.locator(".spList button").first.click()
        expect(page.locator("#spHeading")).to_have_text("1 of 2 selected playlists cached")
        assert not any(B in url for url in fake)
        page.locator("#spAction").click()
        expect(page.locator("#spHeading")).to_have_text("2 of 2 selected playlists cached")
        page.locator('[data-view="find"]').click()
        expect(page.locator(".spSong")).to_have_count(1)
        expect(page.locator(".spSong")).to_contain_text("Night")
        before = len(fake)
        phone = visit(375)
        expect(phone.locator(".spSong")).to_have_count(1)
        assert phone.locator("#spDialog").evaluate("d=>d.scrollWidth<=d.clientWidth")
        phone.locator('[data-view="owned"]').click()
        expect(phone.locator(".spSong")).to_contain_text("Missing from playlist")
        phone.keyboard.press("Escape")
        phone.locator("#spMobile").click()
        expect(phone.locator("#spAction")).to_be_enabled()
        assert len(fake) == before
        assert not errors
        browser.close()


def test_refresh_token_and_restricted_scopes(monkeypatch):
    checkpointed = []
    calls = []

    def request(url, *, token=None, form=None):
        calls.append(url)
        if form:
            assert form["grant_type"] == "refresh_token" and form["refresh_token"] == "previous"
            return dict(access_token="renewed", refresh_token="replacement")
        if token == "old":
            raise api.SpotifyError("Auth", status=401)
        assert token == "renewed"
        return {"ok": True}

    monkeypatch.setattr(api, "_request", request)
    reader = api.Reader(
        "app",
        dict(token="old", refresh="previous", expires=time.time() + 600),
        lambda value=None: checkpointed.append(value),
    )
    assert reader.get("/me") == {"ok": True}
    assert checkpointed[-1]["refresh"] == "replacement" and len(calls) == 3
    monkeypatch.setattr(
        api,
        "_request",
        lambda *a, **k: dict(
            access_token="x",
            refresh_token="y",
            scope="playlist-read-private playlist-modify-private",
        ),
    )
    with pytest.raises(api.SpotifyError):
        api.grant("app", code="code")


def test_rate_limit_and_redirect(monkeypatch):
    from urllib.error import HTTPError

    class Limit:
        def open(self, request, timeout):
            raise HTTPError(
                "https://fixture.invalid",
                429,
                "",
                {"Retry-After": "120"},
                io.BytesIO(b'{"error":{"reason":"QUOTA_EXCEEDED"}}'),
            )

    monkeypatch.setattr(api, "build_opener", lambda _: Limit())
    start = time.time()
    with pytest.raises(api.SpotifyError, match="quota") as err:
        api._request(api.API + "/me")
    assert err.value.retry_at >= start + 120
    assert (
        api._NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.invalid") is None
    )


def test_new_tracks_exclusions_and_login_expiry(tmp_path, fake, monkeypatch):
    hub = library(tmp_path)
    sp = Spotify(hub, HOST, "app")
    url, cookie = sp.begin()
    with sp.edit() as (_, state):
        state["login"]["until"] = 0
    with pytest.raises(Problem):
        sp.authorize(parse_qs(urlsplit(url).query)["state"][0], cookie, "fixture")
    assert not fake
    login(sp)
    monkeypatch.setattr(api.Reader, "playlists", lambda *_: {A: "v1", B: "v1"})
    monkeypatch.setattr(api.Reader, "tracks", lambda *_: [api.compact(entry(FIRST, "Old"))])
    sp.start([A, B])
    assert not finish(sp)["rows"][0]["addedTo"]
    monkeypatch.setattr(api.Reader, "playlists", lambda *_: {A: "v2"})
    monkeypatch.setattr(api.Reader, "tracks", lambda *_: [api.compact(entry(SECOND, "New"))])
    sp.start([A])
    result = finish(sp)
    assert len(result["rows"]) == 1 and result["rows"][0]["addedTo"] == [A]
    assert not result["lists"][1]["fetched"]
    sp.disconnect()
    assert not sp.status()["rows"]
