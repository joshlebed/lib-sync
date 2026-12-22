"""Run with LIBSYNC_BROWSER_TEST=1. PostgreSQL test cluster has no TCP listener."""

import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import pytest

from libsync.hub import Hub
from libsync.lab import laboratory


@contextmanager
def cluster():
    bindir = Path(os.environ["LIBSYNC_PG_BIN"]).resolve()
    with tempfile.TemporaryDirectory(prefix="ls-pg-", dir="/tmp") as name:
        pg = Path(name) / "db"
        env = {"HOME": name, "PATH": os.defpath, "LC_ALL": "C"}
        subprocess.run(
            [
                bindir / "initdb",
                "-D",
                pg,
                "-A",
                "trust",
                "-U",
                "fixture",
                "--locale=C",
                "-E",
                "UTF8",
            ],
            check=True,
            env=env,
            stdout=subprocess.DEVNULL,
        )
        ctl = [bindir / "pg_ctl", "-D", pg, "-w"]
        subprocess.run(
            [
                *ctl,
                "-l",
                Path(name) / "server.log",
                "-o",
                f"-k {name} -c listen_addresses=''",
                "start",
            ],
            env=env,
            check=True,
        )
        try:
            yield f"host={name} user=fixture dbname=postgres"
        finally:
            subprocess.run([*ctl, "stop", "-m", "fast"], env=env, check=True)


@pytest.mark.skipif(
    os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires disposable PostgreSQL and browser"
)
def test_pg_browser_roundtrip(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    monkeypatch.setenv("HOME", str(tmp_path))
    for key in list(os.environ):
        if key.startswith(("PG", "LIBSYNC_HUB_", "SPOTIPY_")):
            monkeypatch.delenv(key)
    with cluster() as dsn, laboratory(dsn) as (hub, clients, urls), sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"), headless=True
        )
        errors = []
        for index, url in enumerate(urls):
            page = browser.new_page(viewport={"width": 1120 if index == 0 else 375, "height": 800})
            page.set_default_timeout(7500)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.emulate_media(color_scheme="light")
            page.goto(url)
            assert page.locator("html").evaluate("el => getComputedStyle(el).colorScheme") == "dark"
            page.locator("#scan").click()
            page.locator(".choices").first.wait_for()
            assert page.locator("#confirm").is_disabled()
            if index == 0:
                assert page.locator(".choices").count() == 2
                page.locator("#cancel").click()
                assert hub.state()["revision"] == 2
                page.locator("#scan").click()
                page.locator(".choices").first.wait_for()
            for choice in page.locator(".choices").all():
                button = choice.get_by_role(
                    "button", name="Use laptop" if index == 0 else "Use server"
                )
                button.click()
                assert button.get_attribute("aria-pressed") == "true"
                button.click()
                assert button.get_attribute("aria-pressed") == "false"
                assert page.locator("#confirm").is_disabled()
                button.click()
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            page.locator("#confirm").click()
            page.locator("#apply").click()
            page.get_by_text("Sync complete", exact=True).wait_for()
            page.close()
        browser.close()
        assert not errors
        assert hub.state()["revision"] == 3
        assert len(hub.state()["tracks"]) == 5
        for client in clients:
            assert client.preview()["items"] == []
            assert client.read()["state"] == hub.state()
        saved = hub.state()
        dest = tmp_path / "reconstructed"
        shutil.copytree(clients[1].root / "blobs", dest / "blobs")
        archive = tmp_path / "restore.gz"
        shutil.copyfile(clients[1].root / "backups" / "catalog.json.gz", archive)
    # Recreate the server after destroying the entire original PostgreSQL cluster.
    with cluster() as dsn:
        restored = Hub(dest, dsn)
        restored.restore(archive)
        assert restored.state() == saved
        assert len(restored.history()) == 3


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_keyboard_only_sync(tmp_path, monkeypatch):
    """Resolve two decisions and commit once without a pointer or a live library."""
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("HOME", str(tmp_path))
    for key in list(os.environ):
        if key.startswith(("LIBSYNC_HUB_", "SPOTIPY_")):
            monkeypatch.delenv(key)

    with laboratory() as (hub, clients, urls), sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"), headless=True
        )
        page = browser.new_page(viewport={"width": 1120, "height": 800})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(urls[0])
        press = page.keyboard.press
        hint = page.locator("#hint")
        confirmation = page.locator("#approval")
        shortcuts = page.locator("#shortcuts")
        rows = page.locator("#rows .track")
        current = page.locator("#rows .track.current")
        search = page.locator("#search")
        original = hub.state()

        expect(page.locator("#scan")).to_be_enabled()
        press("c")
        expect(hint).to_have_text("2 remaining")
        expect(rows).to_have_count(4)
        expect(current).to_contain_text("Mira Vale")
        expect(current.locator("img")).to_have_js_property("complete", True)
        assert current.locator("img").evaluate("e=>e.naturalWidth") > 0
        assert current.bounding_box()["height"] <= 45
        press("ArrowDown")
        expect(current).to_contain_text("Orbit")
        press("Space")
        player = page.locator("#player")
        expect(player).to_have_js_property("readyState", 4)
        expect(player).to_have_js_property("paused", False)
        expect(page.locator("#now")).to_contain_text("Server")
        press("Space")
        expect(player).to_have_js_property("paused", True)
        player.evaluate("audio => audio.currentTime = 8")
        expect(player).to_have_js_property("currentTime", 8)
        assert not (clients[0].music / "Orbit.wav").exists()
        press("b")
        expect(page.locator(".song")).to_have_count(4)
        cover = page.locator(".song img").first
        expect(cover).to_have_js_property("complete", True)
        assert cover.evaluate("e=>e.naturalWidth") > 0
        press("/")
        page.keyboard.type("isla norte")
        expect(page.locator(".song")).to_have_count(1)
        press("Enter")
        press("Space")
        expect(page.locator("#now")).to_contain_text("Café Azul")
        expect(player).to_have_js_property("readyState", 4)
        expect(player).to_have_js_property("paused", False)
        press("Space")
        press("b")
        press("ArrowUp")
        assert hub.state() == original
        press("Control+Enter")
        expect(confirmation).not_to_be_visible()
        expect(page.locator("#confirm")).to_be_disabled()

        press("Shift+Slash")
        expect(shortcuts).to_be_visible()
        press("Escape")
        expect(shortcuts).not_to_be_visible()
        expect(hint).to_have_text("2 remaining")

        press("]")
        expect(rows).to_have_count(2)
        press("h")
        expect(page.locator("#history")).to_be_visible()
        press("h")
        expect(page.locator("#history")).not_to_be_visible()
        expect(rows).to_have_count(2)
        press("[")
        expect(rows).to_have_count(4)

        # Typing a shortcut character in the search box must not choose a side.
        press("/")
        expect(search).to_be_focused()
        page.keyboard.type("sunroom")
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text("Sunroom")
        expect(hint).to_have_text("2 remaining")
        press("Enter")
        expect(search).not_to_be_focused()
        expect(current).to_contain_text("Sunroom")
        press("/")
        expect(search).to_be_focused()
        press("Escape")
        expect(search).to_have_value("")
        expect(rows).to_have_count(4)

        press("/")
        page.keyboard.type("drift")
        press("Enter")
        expect(current).to_contain_text("Drift")
        press("Escape")
        expect(rows).to_have_count(4)
        expect(current).to_contain_text("Drift")
        press("ArrowDown")
        expect(current).not_to_contain_text("Drift")
        press("ArrowUp")
        expect(current).to_contain_text("Drift")

        drift = rows.filter(has_text="Drift").get_by_role("button", name="Use laptop")
        sunroom = rows.filter(has_text="Sunroom").get_by_role("button", name="Use server")
        press("l")
        expect(drift).to_have_attribute("aria-pressed", "true")
        expect(hint).to_have_text("1 remaining")
        expect(current).to_contain_text("Sunroom")
        press("s")
        expect(sunroom).to_have_attribute("aria-pressed", "true")
        expect(hint).to_have_text("Ready to sync")
        press("u")
        expect(sunroom).to_have_attribute("aria-pressed", "false")
        expect(hint).to_have_text("1 remaining")
        expect(page.locator("#confirm")).to_be_disabled()
        press("Shift+u")
        expect(sunroom).to_have_attribute("aria-pressed", "true")
        expect(hint).to_have_text("Ready to sync")

        press("Control+Enter")
        expect(confirmation).to_be_visible()
        press("Escape")
        expect(confirmation).not_to_be_visible()
        expect(hint).to_have_text("Ready to sync")
        assert hub.state() == original

        press("Control+Enter")
        expect(page.locator("#back")).to_be_focused()
        press("Tab")
        expect(page.locator("#apply")).to_be_focused()
        press("Enter")
        expect(page.get_by_text("Sync complete", exact=True)).to_be_visible()
        browser.close()
        assert not errors
        state = hub.state()
        assert state["revision"] == original["revision"] + 1
        assert clients[0].read()["state"] == state
        tracks = {track["name"]: track["tags"] for track in state["tracks"].values()}
        assert tracks["Drift.wav"]["Energy"] == "Warm-up"
        assert "Sunroom.wav" in tracks
        assert "Sunroom (Extended).wav" not in tracks
        assert (clients[0].music / "Sunroom.wav").is_file()
        assert (clients[0].music / "Orbit.wav").is_file()
        assert clients[0].preview()["items"] == []
