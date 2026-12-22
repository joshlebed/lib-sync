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
            page.goto(url)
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
