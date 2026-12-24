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
            case path if path.endswith((".js", ".css")):
                route.fulfill(path=source.with_name(path[1:]))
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
        rows = page.get_by_role("row").and_(page.locator(".track"))

        def choose(index):
            if width < 400:
                page.locator("#view").select_option(str(index))
            elif index < 3:
                page.locator("#views button").nth(index).click()
            else:
                page.locator('#lists button[aria-label="Expand all folders"]').click()
                page.locator(f'#lists [data-index="{index}"]').click()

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
        expect(page.locator("#search")).to_have_value("Ada")
        page.locator("#search").fill("")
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


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_table_workflow():
    from playwright.sync_api import expect, sync_playwright

    source = Path(__file__).parents[2] / "src/libsync"
    tracks = {str(n): {"name": f"demo{n}.mp3", "tags": {"title": f"Song {n}"}} for n in range(500)}
    for i, (artist, bpm, key, labels) in enumerate(
        [
            ("Kölsch", "98.96", "12A", "deep, vocal"),
            ("Ada", "101", "1A", "deep"),
            ("Dana", "100", "11A", "deep, late"),
            ("Ada", "", "2A", "vocal"),
        ]
    ):
        tracks[str(i)]["tags"].update(artist=artist, bpm=bpm, key=key, labels=labels)
    data = {
        "revision": 3,
        "tracks": tracks,
        "folders": [["A"], ["A", "B"], ["Empty"]],
        "playlists": [
            {
                "path": "A / B / Night / Day",
                "parts": ["A", "B", "Night / Day"],
                "ids": ["1", "2", "0", "2", "3"],
            }
        ],
    }
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))

        def serve(route):
            path = route.request.url.removeprefix("http://fixture.invalid/")
            if path == "catalog":
                route.fulfill(json=data)
            elif not path or path.endswith((".css", ".js")):
                route.fulfill(path=source / (path or "catalog.html"))
            else:
                route.fulfill(status=204)

        page.route("**/*", serve)
        page.set_default_timeout(3500)
        page.goto("http://fixture.invalid/")
        rows = page.locator(".track")
        keys = page.keyboard.press
        expect(page.locator("#count")).to_have_text("500 tracks")
        assert rows.count() < 60
        # An untouched cursor resets to the first sorted row. Its anchor must move too.
        for keyboard in (True, False):
            heading = page.locator('[data-sort="title"]')
            heading.click()
            heading.click()
            if keyboard:
                keys("ArrowDown")
                keys("Shift+ArrowDown")
            else:
                rows.nth(1).locator(".col-title b").click(modifiers=["Shift"])
            keys("t")
            assert page.evaluate("edit.ids") == ["499", "498"]
            keys("Escape")
            page.reload()
            expect(rows.first).to_have_attribute("data-id", "0")
        rows.first.focus()
        keys("End")
        expect(page.locator(".track:focus")).to_have_attribute("aria-rowindex", "501")
        keys("Home")
        keys("Control+k")
        page.keyboard.type("night")
        keys("Enter")
        expect(page.locator("#title")).to_have_text("Night / Day")
        expect(rows).to_have_count(5)
        page.set_viewport_size({"width": 1110, "height": 700})
        page.evaluate("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(1))))")
        keys("ArrowDown")
        expect(page.locator(".track:focus")).to_have_attribute("data-index", "1")
        keys("x")
        keys("ArrowLeft")
        keys("Enter")
        expect(page.locator(".track:focus")).to_have_attribute("data-index", "1")
        expect(page.locator("#count")).to_have_text("1 selected")

        def ids():
            return rows.evaluate_all("rs=>rs.map(r=>r.dataset.id)")

        rows.first.locator(".mark").click(position={"x": 2, "y": 2})
        expect(page.locator("#count")).to_have_text("2 selected")
        rows.first.locator(".col-title b").click()
        expect(page.locator("#count")).to_have_text("2 selected")
        rows.first.locator(".mark").click(position={"x": 2, "y": 2})
        bpm = page.locator('[data-sort="bpm"]')
        bpm.click()
        assert ids() == ["0", "2", "2", "1", "3"]
        expect(page.locator("#count")).to_have_text("1 selected")
        bpm.click()
        assert ids() == ["1", "2", "2", "0", "3"]
        bpm.click()
        assert ids() == ["1", "2", "0", "2", "3"]
        page.locator("#search").fill('artist:"kolsch" bpm:99 -tag:techno')
        expect(rows).to_have_count(1)
        assert ids() == ["0"]
        page.locator("#clearFilters").click()
        rows.nth(2).focus()
        keys("m")
        assert ids() == ["1", "2", "0", "2"]
        page.locator("#clearFilters").click()
        page.locator("#filterToggle").click()
        page.locator("#keyFilter").select_option("12a")
        page.locator("#compatible").check()
        assert ids() == ["1", "2", "0", "2"]
        page.locator("#labelFilter").select_option("late")
        assert ids() == ["2", "2"]
        page.locator("#all").check()
        expect(page.locator("#count")).to_have_text("1 selected")
        page.locator("#clearFilters").click()
        expect(page.locator("#count")).to_have_text("1 selected")
        page.locator("#lists input[type=search]").fill("")
        page.locator('#lists [data-index="4"]').click()
        expect(rows).to_have_count(4)
        rows.first.focus()
        keys("p")
        page.locator("#memberOptions button").click()
        expect(rows).to_have_count(5)
        expect(page.locator(".track:focus")).to_have_attribute("data-id", "1")
        page.locator("#back").click()
        expect(rows).to_have_count(4)
        page.locator("#forward").click()
        expect(rows).to_have_count(5)
        page.locator("#columns").click()
        page.locator("#density").select_option("42")
        page.locator("#fieldsList label").filter(has_text="Album").click()
        page.locator("#doneLayout").click()
        expect(page.locator('[data-sort="album"]')).to_have_count(1)
        page.reload()
        expect(page.locator('[data-sort="album"]')).to_have_count(1)
        expect(rows.first).to_have_css("height", "42px")
        assert not errors
        browser.close()


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_local_snapshot_before_hub():
    from playwright.sync_api import expect, sync_playwright

    source = Path(__file__).parents[2] / "src/libsync"
    data = {
        "revision": 1,
        "tracks": {"a": {"name": "a.mp3", "tags": {"title": "First"}}},
        "playlists": [],
    }
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        page = browser.new_page()
        pending = []

        def serve(route):
            path = route.request.url.removeprefix("http://127.0.0.1:8788/")
            if path == "catalog":
                pending.append(route)
            elif path == "snapshot":
                route.fulfill(json={**data, "offline": True})
            elif not path or path.endswith((".css", ".js")):
                route.fulfill(path=source / (path or "catalog.html"))
            else:
                route.fulfill(status=204)

        page.route("**/*", serve)
        page.goto("http://127.0.0.1:8788/", wait_until="domcontentloaded")
        expect(page.locator(".track")).to_have_count(1)
        expect(page.locator("#edit")).to_be_hidden()
        page.locator(".track").focus()
        page.keyboard.press("x")
        pending[0].fulfill(json={**data, "revision": 2})
        expect(page.locator("#revision")).to_have_text("Revision 2")
        expect(page.locator("#edit")).to_be_visible()
        expect(page.locator("#count")).to_have_text("1 selected")
        expect(page.locator(".track")).to_be_focused()
        browser.close()


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
@pytest.mark.parametrize("helper,online", [(False, True), (True, True), (True, False)])
def test_hosted_browser(helper, online):
    """Exercise the hosted release, including local audio routing, without any real media."""
    from playwright.sync_api import expect, sync_playwright

    from libsync.shell import bundle

    origin = "https://library.invalid"
    bridge = "http://127.0.0.1:8788"
    data = dict(
        revision=5,
        playlists=[],
        tracks={
            name: dict(
                name=name + ".mp3",
                sha256=name * 64,
                tags=dict(title=name.upper(), bpm="120", key="1A"),
            )
            for name in "abc"
        },
    )
    errors = []

    def respond(route):
        url = route.request.url
        if url == origin + "/":
            route.fulfill(content_type="text/html", body=bundle()[0])
        elif url == origin + "/catalog" and online:
            route.fulfill(json=data)
        elif url == bridge + "/snapshot" and helper:
            route.fulfill(
                json={**data, "offline": True},
                headers={"Access-Control-Allow-Origin": origin},
            )
        else:
            route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        page = browser.new_page(service_workers="block")
        page.route("**/*", respond)
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.add_init_script("""HTMLMediaElement.prototype.play=async function(){};""")
        page.goto(origin)
        expect(page.locator("#connection")).to_have_text(
            "Saved copy" if not online else "Local audio" if helper else "Streaming"
        )
        expect(page.locator(".track")).to_have_count(3)
        page.locator(".track").first.focus()
        page.keyboard.press("Enter")
        url = bridge + "/play/a/" + "a" * 64 if helper else origin + "/play/a"
        assert page.evaluate("mediaUrl('play','a')") == (url if helper else "/play/a")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        page.locator("#filterToggle").focus()
        page.keyboard.press("]")
        assert page.evaluate("[playerId,current]") == ["b", 2]
        page.keyboard.press("m")
        expect(page.locator("#match")).to_have_attribute("aria-pressed", "true")
        assert page.evaluate("current") == 2
        page.keyboard.press("Shift+ArrowUp")
        expect(page.locator("#count")).to_have_text("2 selected")
        page.keyboard.press("Escape")
        page.keyboard.press("m")
        expect(page.locator(".reference")).to_have_attribute("data-id", "b")
        page.keyboard.press("m")
        expect(page.locator("#match")).to_have_attribute("aria-pressed", "false")
        page.keyboard.press("f")
        page.keyboard.press("Escape")
        expect(page.locator(".track").nth(1)).to_be_focused()
        page.keyboard.press("End")
        page.keyboard.press("j")
        page.keyboard.press("Shift+ArrowUp")
        expect(page.locator("#count")).to_have_text("2 selected")
        page.keyboard.press("Escape")
        page.keyboard.press("Control+k")
        page.keyboard.type("lib")
        page.keyboard.press("Enter")
        expect(page.locator(".track:focus")).to_have_count(1)
        page.keyboard.press("f")
        page.keyboard.type("110")
        page.keyboard.press("ArrowDown")
        expect(page.locator("#bpmMin")).to_have_value("110")
        expect(page.locator(".track").first).to_be_focused()
        assert not errors
        browser.close()
