"""TUI tests driven by Textual's headless pilot with a fake engine.

Skipped automatically if the optional 'soulseek' extra (textual) isn't installed.
"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")

from factories import make_candidate, make_wanted  # noqa: E402
from soulseek_fakes import FakeEngine  # noqa: E402
from textual.widgets import DataTable  # noqa: E402

from libsync.soulseek.tui.app import SoulseekApp  # noqa: E402


def _two_candidates():
    return [
        make_candidate(username="best", filename=r"x\Daft Punk - Around the World.flac"),
        make_candidate(
            username="other",
            filename=r"x\Daft Punk - Around the World.mp3",
            extension="mp3",
            bitrate=320,
        ),
    ]


async def test_search_populates_candidates_then_enter_downloads(monkeypatch, tmp_path):
    monkeypatch.setenv("SOULSEEK_USERNAME", "tester")
    engine = FakeEngine(candidates=_two_candidates())
    app = SoulseekApp(
        [make_wanted()], download_dir=str(tmp_path), engine_factory=lambda on_event: engine
    )
    async with app.run_test() as pilot:
        await pilot.pause()
        assert engine.started is True
        table = app.query_one("#candidates", DataTable)
        assert table.row_count == 2

        await pilot.press("enter")
        await pilot.pause()

        assert len(engine.download_calls) == 1
        assert engine.download_calls[0][0].username == "best"
        downloads = app.query_one("#downloads", DataTable)
        assert downloads.row_count == 1


async def test_skip_advances_without_downloading(monkeypatch, tmp_path):
    monkeypatch.setenv("SOULSEEK_USERNAME", "tester")
    engine = FakeEngine(candidates=_two_candidates())
    app = SoulseekApp(
        [make_wanted(), make_wanted(artist="Justice", title="Genesis")],
        download_dir=str(tmp_path),
        engine_factory=lambda on_event: engine,
    )
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("s")  # skip track 1
        await pilot.pause()
        await pilot.press("s")  # skip track 2
        await pilot.pause()
        assert app.stats["skipped"] == 2
        assert engine.download_calls == []


async def test_login_failure_shows_error(monkeypatch, tmp_path):
    engine = FakeEngine(fail_login=True)
    app = SoulseekApp(
        [make_wanted()], download_dir=str(tmp_path), engine_factory=lambda on_event: engine
    )
    async with app.run_test() as pilot:
        await pilot.pause()
        assert "Login failed" in app.last_status


async def test_auto_rest_picks_top_for_all(monkeypatch, tmp_path):
    monkeypatch.setenv("SOULSEEK_USERNAME", "tester")
    engine = FakeEngine(candidates=_two_candidates())
    app = SoulseekApp(
        [make_wanted(), make_wanted(artist="Justice", title="Genesis")],
        download_dir=str(tmp_path),
        engine_factory=lambda on_event: engine,
    )
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("a")  # auto-pick this and the rest
        await pilot.pause()
        assert len(engine.download_calls) == 2  # both tracks auto-downloaded
