"""Textual messages bridging engine activity into UI updates.

Defined at module level (not nested in the App) so Textual's handler names stay
simple: ``on_transfer_progress``, ``on_transfer_finished``, ``on_engine_signal``.
"""

from __future__ import annotations

from textual.message import Message

from libsync.soulseek.models import Candidate, DownloadProgress, EngineEvent, WantedTrack


class TransferProgress(Message):
    """A progress snapshot for an in-flight download."""

    def __init__(self, key: str, snapshot: DownloadProgress) -> None:
        self.key = key
        self.snapshot = snapshot
        super().__init__()


class TransferFinished(Message):
    """A download reached a terminal state."""

    def __init__(
        self,
        key: str,
        wanted: WantedTrack,
        candidate: Candidate,
        result: DownloadProgress,
        dest: str,
    ) -> None:
        self.key = key
        self.wanted = wanted
        self.candidate = candidate
        self.result = result
        self.dest = dest
        super().__init__()


class EngineSignal(Message):
    """An out-of-band engine event (kicked / disconnected / login failed)."""

    def __init__(self, event: EngineEvent) -> None:
        self.event = event
        super().__init__()
