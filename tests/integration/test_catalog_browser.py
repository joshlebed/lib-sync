"""Isolated browser checks with a synthetic catalog. Block all external requests."""

import os
from pathlib import Path

import pytest


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
@pytest.mark.parametrize("width", [1150, 375])
def test_catalog_interactions(width):
    from playwright.sync_api import expect, sync_playwright

    source = Path(__file__).parents[2] / "src/libsync/catalog.html"
    state = {
        "revision": 5,
        "tracks": {
            "a": {"name": "a.mp3", "tags": {"title": "First", "genre": "House", "artist": "Ada"}},
            "b": {"name": "b.mp3", "tags": {"title": "Second", "genre": "Techno", "rating": "4"}},
            "c": {"name": "c.mp3", "tags": {"review": "pending"}},
            "d": {"name": "d.mp3", "tags": {"review": "pending"}},
        },
        "playlists": [{"path": "Music / Night", "ids": ["b", "a"]}],
    }
    edits = []
    errors = []

    def respond(route):
        request = route.request
        match request.url.removeprefix("http://fixture.invalid"):
            case "/":
                route.fulfill(content_type="text/html", body=source.read_text())
            case "/catalog":
                route.fulfill(json=state)
            case "/edit":
                edits.append((request.post_data_json, request.headers.get("x-libsync")))
                if len(edits) >= 4:
                    route.fulfill(status=409, json={"error": "conflict"})
                else:
                    route.fulfill(json={"revision": 5 + len(edits)})
            case "/history":
                route.fulfill(json=[{"revision": 8, "summary": "Edited tags", "at": "2026-01-01"}])
            case _:
                route.abort()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        page = browser.new_page(viewport={"width": width, "height": 700})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", respond)
        page.set_default_timeout(3500)
        page.goto("http://fixture.invalid/")
        rows = page.get_by_role("option").and_(page.locator(".track"))

        def choose(index):
            if width < 400:
                page.locator("#view").select_option(str(index))
            else:
                page.locator("aside button").nth(index).click()

        expect(rows).to_have_count(2)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        press = page.keyboard.press
        press("/")
        page.keyboard.type("Ada")
        expect(rows).to_have_count(1)
        press("ArrowDown")
        press("Space")
        expect(page.locator("audio")).to_have_attribute("src", "/play/a")
        choose(3)
        expect(rows.first).to_contain_text("Second")
        rows.first.focus()
        press("Shift+ArrowDown")
        expect(page.locator("#count")).to_have_text("2 selected")
        press("e")
        page.locator('[name="labels"]').fill("warm, deep")
        press("Control+Enter")
        expect(page.locator("#revision")).to_have_text("Revision 6")
        assert edits == [
            ({"revision": 5, "ids": ["b", "a"], "changes": {"add_labels": "warm, deep"}}, "1")
        ]
        choose(1)
        rows.first.click()
        page.locator("#approve").click()
        press("Escape")
        assert len(edits) == 1
        page.locator("#approve").click()
        page.locator("#save").click()
        expect(rows).to_have_count(1)
        assert edits[-1][0] == {"revision": 6, "ids": ["c"], "changes": {"review": "approved"}}
        page.locator("#dismiss").click()
        page.locator("#save").click()
        expect(rows).to_have_count(0)
        assert edits[-1][0]["changes"] == {"review": "dismissed"}
        choose(0)
        expect(rows).to_have_count(3)
        page.locator("#history").click()
        expect(page.locator("#entries")).to_contain_text("Edited tags")
        press("Escape")
        rows.first.focus()
        press("e")
        page.locator('[name="genre"]').fill("Disco")
        page.locator("#save").click()
        expect(page.locator("#failure")).to_contain_text("Reload")
        expect(page.locator("#revision")).to_have_text("Revision 8")
        assert not errors
        browser.close()
