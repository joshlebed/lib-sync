"""UI-agnostic Soulseek search/download engine.

Owns the aioslsk client, the search throttle, the download concurrency cap, and
the search cache, and exposes a small async API that both the TUI and a headless
runner consume. The aioslsk client is *injected* (built by ``config`` in
production, faked in tests), and aioslsk's own symbols are imported lazily, so
this module imports cleanly without aioslsk present.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from libsync.soulseek.models import Candidate, DownloadProgress, EngineEvent, WantedTrack
from libsync.soulseek.ranking import rank
from libsync.utils.constants import (
    SOULSEEK_MAX_CONCURRENT_DOWNLOADS,
    SOULSEEK_SEARCH_COLLECT_S,
    SOULSEEK_SEARCH_INTERVAL_S,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from libsync.soulseek.cache import SoulseekSearchCache

logger = logging.getLogger("libsync")

_UNSET: Any = object()

_TERMINAL_STATUSES = frozenset({"done", "failed", "cancelled"})

# aioslsk TransferState.State member name -> coarse UI status.
_STATE_TO_STATUS = {
    "COMPLETE": "done",
    "FAILED": "failed",
    "INCOMPLETE": "failed",
    "ABORTED": "cancelled",
    "DOWNLOADING": "downloading",
    "INITIALIZING": "downloading",
    "UPLOADING": "downloading",
    "QUEUED": "queued",
    "VIRGIN": "queued",
    "PAUSED": "queued",
    "UNSET": "queued",
}


class SoulSeekEngine:
    """Search and download from Soulseek with rate limiting and caching."""

    def __init__(
        self,
        client: Any,
        *,
        search_interval_s: float = SOULSEEK_SEARCH_INTERVAL_S,
        search_collect_s: float = SOULSEEK_SEARCH_COLLECT_S,
        max_concurrent_downloads: int = SOULSEEK_MAX_CONCURRENT_DOWNLOADS,
        cache: SoulseekSearchCache | None = None,
        on_event: Callable[[EngineEvent], None] | None = None,
        download_poll_interval_s: float = 0.5,
    ):
        self._client = client
        self._search_interval_s = search_interval_s
        self._search_collect_s = search_collect_s
        self._cache = cache
        self._on_event = on_event
        self._download_poll_interval_s = download_poll_interval_s

        self._search_lock = asyncio.Lock()
        self._last_search_monotonic: float | None = None
        self._dl_sem = asyncio.Semaphore(max_concurrent_downloads)
        self._kicked = asyncio.Event()

    @classmethod
    def from_env(cls, *, cache: Any = _UNSET, **kwargs: Any) -> SoulSeekEngine:
        """Build an engine with a real aioslsk client.

        Omit ``cache`` to use the default on-disk cache; pass ``cache=None`` to
        disable caching entirely (e.g. ``--ignore-cache``).
        """
        from libsync.soulseek.config import build_client

        if cache is _UNSET:
            from libsync.soulseek.cache import SoulseekSearchCache
            from libsync.utils.filepath_utils import get_soulseek_search_cache_path

            cache = SoulseekSearchCache(get_soulseek_search_cache_path())
        return cls(build_client(), cache=cache, **kwargs)

    @property
    def kicked(self) -> bool:
        """True once the server kicked us (relogged elsewhere)."""
        return self._kicked.is_set()

    # -- lifecycle --------------------------------------------------------

    async def start(self) -> None:
        """Register events, connect, and log in (raises on bad credentials)."""
        self._register_events()
        await self._client.start()
        await self._client.login()
        self._emit("session_started")

    async def stop(self) -> None:
        await self._client.stop()

    async def __aenter__(self) -> SoulSeekEngine:
        await self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.stop()

    def _register_events(self) -> None:
        try:
            from aioslsk.events import KickedEvent, SessionDestroyedEvent
        except ImportError:
            logger.debug("aioslsk not available; skipping event registration")
            return
        self._client.events.register(KickedEvent, self._on_kicked)
        self._client.events.register(SessionDestroyedEvent, self._on_disconnected)

    async def _on_kicked(self, event: object) -> None:
        # One-connection-per-username: another client logged in as us. Clean
        # shutdown, NO auto-reconnect (reconnecting would start a kick war).
        logger.warning("Soulseek server kicked us (logged in elsewhere); ending session")
        self._kicked.set()
        self._emit("kicked", "Another client logged in as this account; session ended.")

    async def _on_disconnected(self, event: object) -> None:
        self._emit("disconnected")

    # -- search -----------------------------------------------------------

    async def search_candidates(
        self,
        wanted: WantedTrack,
        *,
        collect_s: float | None = None,
        use_cache: bool = True,
    ) -> list[Candidate]:
        """Search for one track and return candidates ranked best-first."""
        query = wanted.query
        if use_cache and self._cache is not None:
            cached = self._cache.get(query)
            if cached is not None:
                logger.debug(f"Soulseek cache hit for '{query}' ({len(cached)} candidates)")
                return cached

        collect_s = self._search_collect_s if collect_s is None else collect_s
        request = await self._throttled_search(query)
        await asyncio.sleep(collect_s)

        results = getattr(request, "results", None) or []
        ranked = rank(self._results_to_candidates(results), wanted)
        logger.info(f"Soulseek search '{query}': {len(ranked)} candidates")
        if self._cache is not None:
            self._cache.set(query, ranked)
        return ranked

    async def _throttled_search(self, query: str) -> Any:
        """Send a search no sooner than ``search_interval_s`` after the last one."""
        async with self._search_lock:
            if self._last_search_monotonic is not None:
                gap = self._search_interval_s - (time.monotonic() - self._last_search_monotonic)
                if gap > 0:
                    logger.debug(f"Search throttle: waiting {gap:.1f}s")
                    await asyncio.sleep(gap)
            request = await self._client.searches.search(query)
            self._last_search_monotonic = time.monotonic()
        return request

    @staticmethod
    def _results_to_candidates(results: Any) -> list[Candidate]:
        candidates: list[Candidate] = []
        for result in results:
            for file in getattr(result, "shared_items", None) or []:
                candidates.append(Candidate.from_search_result(result, file, locked=False))
            for file in getattr(result, "locked_results", None) or []:
                candidates.append(Candidate.from_search_result(result, file, locked=True))
        return candidates

    # -- download ---------------------------------------------------------

    async def download(
        self,
        candidate: Candidate,
        dest_path: str | None = None,
        *,
        progress: Callable[[DownloadProgress], None] | None = None,
        timeout_s: float | None = None,
    ) -> DownloadProgress:
        """Download a candidate (concurrency-capped), returning the final state.

        Polls the aioslsk ``Transfer`` until it finalizes, invoking ``progress``
        with a snapshot on each tick. If ``timeout_s`` elapses before completion
        (e.g. a peer that never connects), the transfer is aborted and reported
        as failed.
        """
        async with self._dl_sem:
            transfer = await self._client.transfers.download(candidate.username, candidate.filename)
            if dest_path is not None:
                transfer.local_path = dest_path
            return await self._await_transfer(transfer, candidate, progress, timeout_s)

    async def _await_transfer(
        self,
        transfer: Any,
        candidate: Candidate,
        progress: Callable[[DownloadProgress], None] | None,
        timeout_s: float | None,
    ) -> DownloadProgress:
        started = time.monotonic()
        while True:
            snap = _read_progress(transfer, candidate)
            if progress is not None:
                progress(snap)
            if snap.status in _TERMINAL_STATUSES:
                return snap
            if timeout_s is not None and (time.monotonic() - started) > timeout_s:
                await self._abort(transfer)
                snap = DownloadProgress(
                    status="failed",
                    bytes_transferred=snap.bytes_transferred,
                    filesize=snap.filesize,
                    fail_reason=f"timed out after {timeout_s:.0f}s",
                )
                if progress is not None:
                    progress(snap)
                return snap
            await asyncio.sleep(self._download_poll_interval_s)

    async def _abort(self, transfer: Any) -> None:
        try:
            await self._client.transfers.abort(transfer)
        except Exception as exc:  # noqa: BLE001 - best-effort cleanup
            logger.warning(f"Failed to abort transfer: {exc}")

    # -- helpers ----------------------------------------------------------

    def _emit(self, kind: str, detail: str = "", **data: Any) -> None:
        if self._on_event is not None:
            self._on_event(EngineEvent(kind=kind, detail=detail, data=data))


def _state_name(state: Any) -> str:
    """Normalize an aioslsk transfer state (enum member or State subclass) to a name."""
    if state is None:
        return ""
    if hasattr(state, "name"):  # enum member, e.g. TransferState.State.DOWNLOADING
        return str(state.name).upper()
    cls = type(state).__name__  # State subclass instance, e.g. DownloadingState
    return cls[:-5].upper() if cls.endswith("State") else cls.upper()


def _read_progress(transfer: Any, candidate: Candidate) -> DownloadProgress:
    """Read a coarse, UI-agnostic snapshot from an aioslsk ``Transfer``.

    Prefers ``take_progress_snapshot()`` (the rich, confirmed API) and falls back
    to reading attributes directly. aioslsk has no percentage field, so callers
    compute it from bytes/filesize via ``DownloadProgress.pct``.
    """
    snapshot = None
    if hasattr(transfer, "take_progress_snapshot"):
        try:
            snapshot = transfer.take_progress_snapshot()
        except Exception:  # noqa: BLE001 - tolerate beta API differences
            snapshot = None

    source = snapshot if snapshot is not None else transfer
    bytes_xfer = getattr(source, "bytes_transferred", None)
    if bytes_xfer is None:
        bytes_xfer = getattr(source, "bytes_transfered", 0) or 0  # aioslsk's spelling
    speed = float(getattr(source, "speed", 0.0) or 0.0)
    if not speed and hasattr(transfer, "get_speed"):
        try:
            speed = float(transfer.get_speed())
        except Exception:  # noqa: BLE001
            speed = 0.0
    fail_reason = getattr(source, "fail_reason", None) or getattr(source, "abort_reason", None)
    filesize = getattr(transfer, "filesize", None) or candidate.filesize or None

    status = _STATE_TO_STATUS.get(_state_name(getattr(source, "state", None)), "downloading")
    return DownloadProgress(
        status=status,
        bytes_transferred=int(bytes_xfer or 0),
        filesize=filesize,
        speed=speed,
        fail_reason=fail_reason,
    )
