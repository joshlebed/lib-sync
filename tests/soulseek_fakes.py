"""A fake SoulSeekEngine for headless/TUI tests (no network, no aioslsk)."""

from __future__ import annotations

from typing import Any

from libsync.soulseek.models import Candidate, DownloadProgress, WantedTrack


class FakeEngine:
    """Duck-typed stand-in for SoulSeekEngine."""

    def __init__(
        self,
        *,
        candidates: list[Candidate] | None = None,
        candidates_by_query: dict[str, list[Candidate]] | None = None,
        download_status: str = "done",
        download_statuses: list[str] | None = None,
        kicked: bool = False,
        fail_login: bool = False,
        on_event: Any = None,
    ) -> None:
        self._candidates = candidates if candidates is not None else []
        self._candidates_by_query = candidates_by_query or {}
        self.download_status = download_status
        self._download_statuses = list(download_statuses) if download_statuses else []
        self._kicked = kicked
        self._fail_login = fail_login
        self.on_event = on_event

        self.started = False
        self.stopped = False
        self.search_calls: list[WantedTrack] = []
        self.download_calls: list[tuple[Candidate, str | None]] = []

    @property
    def kicked(self) -> bool:
        return self._kicked

    async def start(self) -> None:
        if self._fail_login:
            raise RuntimeError("INVALIDPASS")
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def search_candidates(
        self, wanted: WantedTrack, *, collect_s: Any = None, use_cache: bool = True
    ) -> list[Candidate]:
        self.search_calls.append(wanted)
        return list(self._candidates_by_query.get(wanted.query, self._candidates))

    async def download(
        self,
        candidate: Candidate,
        dest: str | None = None,
        *,
        progress: Any = None,
        timeout_s: Any = None,
    ) -> DownloadProgress:
        self.download_calls.append((candidate, dest))
        status = self._download_statuses.pop(0) if self._download_statuses else self.download_status
        size = candidate.filesize or 1000
        if progress is not None:
            progress(DownloadProgress("downloading", size // 2, size, speed=1000.0))
        final = DownloadProgress(
            status,
            bytes_transferred=size if status == "done" else 0,
            filesize=size,
            speed=1000.0 if status == "done" else 0.0,
            fail_reason=None if status == "done" else "peer unreachable",
        )
        if progress is not None:
            progress(final)
        return final
