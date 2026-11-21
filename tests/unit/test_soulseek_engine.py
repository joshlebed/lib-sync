"""Tests for libsync.soulseek.engine.

The engine takes an injected aioslsk-style client, so these tests drive it with
plain duck-typed fakes and never import aioslsk.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from factories import make_candidate, make_wanted

from libsync.soulseek.cache import SoulseekSearchCache
from libsync.soulseek.engine import SoulSeekEngine

# --- fakes -----------------------------------------------------------------


def _attr(key, value):
    return SimpleNamespace(key=key, value=value)


def _file(filename, filesize=1000, extension="", attributes=None):
    return SimpleNamespace(
        filename=filename, filesize=filesize, extension=extension, attributes=attributes or []
    )


def _result(
    username="dj", has_free_slots=True, avg_speed=100, queue_size=0, shared=None, locked=None
):
    return SimpleNamespace(
        username=username,
        has_free_slots=has_free_slots,
        avg_speed=avg_speed,
        queue_size=queue_size,
        shared_items=shared or [],
        locked_results=locked or [],
    )


class FakeSearchManager:
    def __init__(self, results):
        self._results = results
        self.queries: list[str] = []

    async def search(self, query):
        self.queries.append(query)
        return SimpleNamespace(query=query, results=self._results)


class FakeTransfer:
    """Yields a scripted sequence of progress snapshots, holding the last."""

    def __init__(self, snapshots, filesize=1000):
        self._snaps = list(snapshots)
        self.filesize = filesize
        self.local_path = None

    def take_progress_snapshot(self):
        return self._snaps.pop(0) if len(self._snaps) > 1 else self._snaps[0]


def _snap(state_name, bytes_t=0, speed=0.0, fail_reason=None, abort_reason=None):
    return SimpleNamespace(
        state=SimpleNamespace(name=state_name),
        bytes_transfered=bytes_t,
        speed=speed,
        fail_reason=fail_reason,
        abort_reason=abort_reason,
    )


class FakeTransferManager:
    def __init__(self, transfer):
        self._transfer = transfer
        self.calls: list[tuple[str, str]] = []
        self.aborted: list[object] = []

    async def download(self, username, filename, paused=False):
        self.calls.append((username, filename))
        return self._transfer

    async def abort(self, transfer):
        self.aborted.append(transfer)


class FakeEvents:
    def __init__(self):
        self.registered: list[tuple] = []

    def register(self, event_class, listener):
        self.registered.append((event_class, listener))


class FakeClient:
    def __init__(self, results=None, transfer=None):
        self.searches = FakeSearchManager(results or [])
        self.transfers = FakeTransferManager(transfer)
        self.events = FakeEvents()
        self.started = self.logged_in = self.stopped = False

    async def start(self):
        self.started = True

    async def login(self):
        self.logged_in = True

    async def stop(self):
        self.stopped = True


# --- search ----------------------------------------------------------------


async def test_search_returns_ranked_candidates_with_locked_last():
    results = [
        _result(
            username="peer",
            shared=[_file(r"x\Daft Punk - Around the World.flac", extension="flac")],
            locked=[_file(r"x\Daft Punk - Around the World (locked).flac", extension="flac")],
        )
    ]
    engine = SoulSeekEngine(FakeClient(results=results), cache=None)
    out = await engine.search_candidates(make_wanted(), collect_s=0)
    assert len(out) == 2
    assert out[0].locked is False
    assert out[-1].locked is True


async def test_search_uses_cache_on_second_call(tmp_path):
    client = FakeClient(results=[_result(shared=[_file(r"x\Daft Punk - Around the World.flac")])])
    cache = SoulseekSearchCache(str(tmp_path / "c.db"))
    engine = SoulSeekEngine(client, cache=cache)
    first = await engine.search_candidates(make_wanted(), collect_s=0)
    second = await engine.search_candidates(make_wanted(), collect_s=0)
    assert first == second
    assert client.searches.queries == ["daft punk around the world"]  # only searched once


async def test_search_bypasses_cache_when_disabled(tmp_path):
    client = FakeClient(results=[_result(shared=[_file(r"x\Daft Punk - Around the World.flac")])])
    cache = SoulseekSearchCache(str(tmp_path / "c.db"))
    engine = SoulSeekEngine(client, cache=cache)
    await engine.search_candidates(make_wanted(), collect_s=0)
    await engine.search_candidates(make_wanted(), collect_s=0, use_cache=False)
    assert len(client.searches.queries) == 2


# --- throttle --------------------------------------------------------------


async def test_search_throttle_waits_remaining_interval(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    # Control the engine's clock: set@100, gap-check@102, set@(after sleep).
    clock = iter([100.0, 102.0, 106.5])
    monkeypatch.setattr(
        "libsync.soulseek.engine.time", SimpleNamespace(monotonic=lambda: next(clock))
    )

    client = FakeClient(results=[])
    engine = SoulSeekEngine(client, search_interval_s=6.5, search_collect_s=0, cache=None)
    await engine.search_candidates(make_wanted(), collect_s=0)  # first: no throttle wait
    await engine.search_candidates(make_wanted(artist="b", title="c"), collect_s=0)

    # The throttle should have slept ~ (6.5 - (102-100)) = 4.5s.
    assert max(sleeps) == pytest.approx(4.5)


# --- download --------------------------------------------------------------


async def test_download_sets_local_path_and_reports_progress_to_completion():
    transfer = FakeTransfer(
        snapshots=[
            _snap("QUEUED", 0),
            _snap("DOWNLOADING", 500, speed=1000.0),
            _snap("COMPLETE", 1000),
        ],
        filesize=1000,
    )
    client = FakeClient(transfer=transfer)
    engine = SoulSeekEngine(client, download_poll_interval_s=0, cache=None)

    progress = []
    cand = make_candidate(username="dj_mike", filename=r"x\Song.flac")
    result = await engine.download(cand, "/dl/Song.flac", progress=progress.append)

    assert client.transfers.calls == [("dj_mike", r"x\Song.flac")]
    assert transfer.local_path == "/dl/Song.flac"
    assert result.status == "done"
    assert result.pct == 1.0
    assert [p.status for p in progress] == ["queued", "downloading", "done"]
    assert any(p.speed == 1000.0 for p in progress)


async def test_download_reports_failure():
    transfer = FakeTransfer(
        snapshots=[_snap("FAILED", 0, fail_reason="connection refused")], filesize=1000
    )
    engine = SoulSeekEngine(FakeClient(transfer=transfer), download_poll_interval_s=0, cache=None)
    result = await engine.download(make_candidate(), None, progress=None)
    assert result.status == "failed"
    assert result.fail_reason == "connection refused"


async def test_download_times_out_and_aborts(monkeypatch):
    # A transfer that never finalizes.
    transfer = FakeTransfer(snapshots=[_snap("DOWNLOADING", 100)], filesize=1000)
    client = FakeClient(transfer=transfer)
    engine = SoulSeekEngine(client, download_poll_interval_s=0, cache=None)

    # Advance the engine clock so the timeout trips on the first check.
    clock = iter([0.0, 100.0, 100.0, 100.0])
    monkeypatch.setattr(
        "libsync.soulseek.engine.time", SimpleNamespace(monotonic=lambda: next(clock))
    )

    result = await engine.download(make_candidate(), None, timeout_s=5)
    assert result.status == "failed"
    assert "timed out" in (result.fail_reason or "")
    assert client.transfers.aborted == [transfer]


async def test_download_concurrency_capped():
    """The semaphore must keep concurrent downloads at/under the configured cap."""
    state = {"in_flight": 0, "peak": 0}

    class SlowTransfers:
        async def download(self, username, filename, paused=False):
            state["in_flight"] += 1
            state["peak"] = max(state["peak"], state["in_flight"])
            await asyncio.sleep(0)  # yield so siblings can interleave
            state["in_flight"] -= 1
            return FakeTransfer(snapshots=[_snap("COMPLETE", 1000)], filesize=1000)

        async def abort(self, transfer):
            pass

    client = FakeClient()
    client.transfers = SlowTransfers()
    engine = SoulSeekEngine(client, max_concurrent_downloads=2, download_poll_interval_s=0)

    await asyncio.gather(*(engine.download(make_candidate(), None) for _ in range(5)))
    assert state["peak"] <= 2


# --- lifecycle / events ----------------------------------------------------


async def test_start_connects_logs_in_and_emits_event():
    events = []
    client = FakeClient()
    engine = SoulSeekEngine(client, on_event=events.append)
    await engine.start()
    assert client.started and client.logged_in
    assert any(e.kind == "session_started" for e in events)


async def test_kicked_sets_flag_and_emits():
    events = []
    engine = SoulSeekEngine(FakeClient(), on_event=events.append)
    await engine._on_kicked(object())
    assert engine.kicked is True
    assert any(e.kind == "kicked" for e in events)


async def test_stop_calls_client_stop():
    client = FakeClient()
    engine = SoulSeekEngine(client)
    await engine.stop()
    assert client.stopped is True
