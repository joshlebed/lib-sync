"""Tests for libsync.soulseek.headless (--auto runner) and audit trail."""

from __future__ import annotations

import csv

from factories import make_candidate, make_wanted
from soulseek_fakes import FakeEngine

from libsync.soulseek.headless import run_auto
from libsync.utils.filepath_utils import get_soulseek_log_csv_path


def _read_audit() -> list[dict]:
    with open(get_soulseek_log_csv_path(), encoding="utf-8") as f:
        return list(csv.DictReader(f))


async def test_run_auto_downloads_top_non_locked(tmp_path):
    engine = FakeEngine(
        candidates=[
            make_candidate(username="locked", locked=True),
            make_candidate(username="best"),
            make_candidate(username="second"),
        ]
    )
    summary = await run_auto(
        [make_wanted()], engine, download_dir=str(tmp_path), progress_bars=False
    )
    assert summary == {"done": 1, "failed": 0, "skipped": 0}
    assert [c.username for c, _ in engine.download_calls] == ["best"]
    rows = _read_audit()
    assert rows[-1]["status"] == "done"
    assert rows[-1]["username"] == "best"


async def test_run_auto_no_results_records_skip(tmp_path):
    engine = FakeEngine(candidates=[])
    summary = await run_auto(
        [make_wanted()], engine, download_dir=str(tmp_path), progress_bars=False
    )
    assert summary == {"done": 0, "failed": 0, "skipped": 1}
    assert engine.download_calls == []
    assert _read_audit()[-1]["status"] == "no_results"


async def test_run_auto_retries_next_candidate_on_failure(tmp_path):
    engine = FakeEngine(
        candidates=[make_candidate(username="flaky"), make_candidate(username="good")],
        download_statuses=["failed", "done"],
    )
    summary = await run_auto(
        [make_wanted()], engine, download_dir=str(tmp_path), progress_bars=False
    )
    assert summary["done"] == 1
    assert [c.username for c, _ in engine.download_calls] == ["flaky", "good"]


async def test_run_auto_stops_when_kicked(tmp_path):
    engine = FakeEngine(candidates=[make_candidate()], kicked=True)
    summary = await run_auto(
        [make_wanted(), make_wanted(artist="b", title="c")],
        engine,
        download_dir=str(tmp_path),
        progress_bars=False,
    )
    assert engine.search_calls == []  # bailed before searching
    assert summary == {"done": 0, "failed": 0, "skipped": 0}
