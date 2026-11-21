"""Textual TUI: per-track candidate picker + live downloads dashboard.

Flow: a single background worker walks the want-list; for each track it searches,
shows ranked candidates, and waits for the user to pick one (always prompt).
Picking starts a concurrent download worker and advances to the next track, so
transfers stream in the background while the user keeps choosing.

The engine runs on Textual's own asyncio loop, so engine callbacks reach the UI
via ``post_message`` (no threads). The engine is injected via ``engine_factory``
so tests can drive the UI with a fake.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable
from typing import Any

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.widgets import DataTable, Footer, Header, Input, Label, Static

from libsync.soulseek.models import Candidate, DownloadProgress, EngineEvent, WantedTrack
from libsync.soulseek.tui.messages import EngineSignal, TransferFinished, TransferProgress
from libsync.utils.filepath_utils import get_soulseek_download_dir

logger = logging.getLogger("libsync")

# Choice sentinels returned by the per-track picker.
_SKIP = object()


class _EditQuery:
    def __init__(self, query: str) -> None:
        self.query = query


def _bar(pct: float) -> str:
    filled = int(round(max(0.0, min(1.0, pct)) * 10))
    return "█" * filled + "░" * (10 - filled) + f" {pct * 100:3.0f}%"


def _speed(bytes_per_s: float) -> str:
    return f"{bytes_per_s / 1024:.0f} KB/s" if bytes_per_s else ""


class SoulseekApp(App):
    """Interactive Soulseek search/download app."""

    CSS = """
    #track { height: 1; padding: 0 1; text-style: bold; }
    #status { height: 1; padding: 0 1; color: $text-muted; }
    #queryinput { display: none; }
    .section { height: 1; padding: 0 1; color: $accent; text-style: bold; }
    #candidates { height: 1fr; }
    #downloads { height: 10; }
    """

    BINDINGS = [
        Binding("enter", "pick", "Download"),
        Binding("s", "skip", "Skip"),
        Binding("a", "auto_rest", "Auto-pick rest"),
        Binding("e", "edit_query", "Edit query"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(
        self,
        want_list: list[WantedTrack],
        *,
        cache: Any = None,
        download_dir: str | None = None,
        engine_factory: Callable[[Callable[[EngineEvent], None]], Any] | None = None,
    ) -> None:
        super().__init__()
        self.want_list = want_list
        self._cache = cache
        self._download_dir = download_dir or str(get_soulseek_download_dir())
        self._engine_factory = engine_factory
        self.engine: Any = None

        self._pick_waiter: asyncio.Future | None = None
        self._auto_rest = False
        self._dl_counter = 0
        self._active_downloads = 0
        self._current_candidates: list[Candidate] = []
        self._current_wanted: WantedTrack | None = None
        self.stats = {"done": 0, "failed": 0, "skipped": 0}
        self._all_done = False
        self.last_status = ""  # plain-text mirror of the status line (for tests)

    # -- layout -----------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("", id="track")
        yield Static("", id="status")
        yield DataTable(id="candidates", cursor_type="row", zebra_stripes=True)
        yield Input(placeholder="edit search query, Enter to re-search", id="queryinput")
        yield Label("Downloads", classes="section")
        yield DataTable(id="downloads", cursor_type="row")
        yield Footer()

    def on_mount(self) -> None:
        cand = self.query_one("#candidates", DataTable)
        cand.add_columns("#", "user", "file", "fmt", "kbps", "size", "slot", "score")
        downloads = self.query_one("#downloads", DataTable)
        downloads.add_column("track", key="track")
        downloads.add_column("user", key="user")
        downloads.add_column("state", key="state")
        downloads.add_column("progress", key="progress")
        downloads.add_column("speed", key="speed")
        self.query_one("#queryinput", Input).display = False
        self.run_worker(self._session(), exclusive=True)

    # -- session driver ---------------------------------------------------

    async def _session(self) -> None:
        self._set_status("Connecting to Soulseek…")
        if self._engine_factory is not None:
            self.engine = self._engine_factory(self._on_engine_event)
        else:
            from libsync.soulseek.engine import SoulSeekEngine

            self.engine = SoulSeekEngine.from_env(cache=self._cache, on_event=self._on_engine_event)

        try:
            await self.engine.start()
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"Login failed: {exc}  —  check SOULSEEK_* in .env", error=True)
            return

        self._set_status(f"Connected as {os.environ.get('SOULSEEK_USERNAME', '?')}")
        for index, wanted in enumerate(self.want_list):
            if self.engine.kicked:
                break
            await self._process_track(index, wanted)

        self._all_done = True
        self._refresh_status()

    async def _process_track(self, index: int, wanted: WantedTrack) -> None:
        self._current_wanted = wanted
        search_wanted = wanted
        while True:
            self._update_track_header(index, wanted, searching=True)
            candidates = await self.engine.search_candidates(search_wanted)
            self._current_candidates = candidates
            self._populate_candidates(candidates)
            self._update_track_header(index, wanted, searching=False, count=len(candidates))

            downloadable = [c for c in candidates if not c.locked]
            if self._auto_rest:
                choice: Any = downloadable[0] if downloadable else _SKIP
            else:
                choice = await self._await_choice()

            if choice is _SKIP:
                self.stats["skipped"] += 1
                self._refresh_status()
                return
            if isinstance(choice, _EditQuery):
                search_wanted = WantedTrack(artist="", title=choice.query, source=wanted.source)
                continue
            # A candidate was chosen.
            self._start_download(wanted, choice)
            return

    def _await_choice(self) -> asyncio.Future:
        self._pick_waiter = asyncio.get_running_loop().create_future()
        return self._pick_waiter

    def _resolve_choice(self, value: Any) -> None:
        if value is None:
            self.bell()
            return
        if self._pick_waiter is not None and not self._pick_waiter.done():
            self._pick_waiter.set_result(value)

    # -- candidate table --------------------------------------------------

    def _populate_candidates(self, candidates: list[Candidate]) -> None:
        table = self.query_one("#candidates", DataTable)
        table.clear()
        for i, c in enumerate(candidates):
            slot = "LOCK" if c.locked else ("free" if c.has_free_slots else f"q{c.queue_length}")
            kbps = "FLAC" if c.is_lossless else (str(c.bitrate) if c.bitrate else "?")
            table.add_row(
                str(i + 1),
                c.username[:16],
                c.basename[:54],
                c.extension[:5],
                kbps,
                f"{c.size_mb:.0f}MB",
                slot,
                f"{c.score:.2f}",
                key=str(i),
            )
        if candidates:
            table.focus()

    def _highlighted_candidate(self) -> Candidate | None:
        table = self.query_one("#candidates", DataTable)
        row = table.cursor_row
        if 0 <= row < len(self._current_candidates):
            return self._current_candidates[row]
        return None

    def _top_downloadable(self) -> Candidate | None:
        return next((c for c in self._current_candidates if not c.locked), None)

    # -- downloads --------------------------------------------------------

    def _start_download(self, wanted: WantedTrack, candidate: Candidate) -> None:
        self._dl_counter += 1
        key = f"dl{self._dl_counter}"
        table = self.query_one("#downloads", DataTable)
        table.add_row(
            wanted.target_stem[:34], candidate.username[:16], "queued", _bar(0.0), "", key=key
        )
        self._active_downloads += 1
        self._refresh_status()
        self.run_worker(self._download(key, wanted, candidate), group="downloads")

    async def _download(self, key: str, wanted: WantedTrack, candidate: Candidate) -> None:
        dest = os.path.join(self._download_dir, wanted.target_filename(candidate.extension))

        def progress(snapshot: DownloadProgress) -> None:
            self.post_message(TransferProgress(key, snapshot))

        try:
            result = await self.engine.download(candidate, dest, progress=progress, timeout_s=300)
        except Exception as exc:  # noqa: BLE001
            result = DownloadProgress(status="failed", fail_reason=str(exc))
        self.post_message(TransferFinished(key, wanted, candidate, result, dest))

    def on_transfer_progress(self, message: TransferProgress) -> None:
        self._update_download_row(message.key, message.snapshot)

    def on_transfer_finished(self, message: TransferFinished) -> None:
        from libsync.soulseek import audit

        self._active_downloads -= 1
        self.stats["done" if message.result.status == "done" else "failed"] += 1
        audit.record(message.wanted, message.candidate, message.result, message.dest)
        self._update_download_row(message.key, message.result)
        self._refresh_status()

    def _update_download_row(self, key: str, snapshot: DownloadProgress) -> None:
        table = self.query_one("#downloads", DataTable)
        try:
            table.update_cell(key, "state", snapshot.status)
            table.update_cell(key, "progress", _bar(snapshot.pct))
            table.update_cell(key, "speed", _speed(snapshot.speed))
        except Exception:  # noqa: BLE001 - row may have been removed
            pass

    # -- engine events ----------------------------------------------------

    def _on_engine_event(self, event: EngineEvent) -> None:
        # Called by the engine on the same loop; forward as a UI message.
        self.post_message(EngineSignal(event))

    def on_engine_signal(self, message: EngineSignal) -> None:
        event = message.event
        if event.kind == "kicked":
            self._set_status(
                "Kicked: another client logged in as this account. Session ended.", error=True
            )
        elif event.kind == "disconnected":
            self._set_status("Disconnected from Soulseek.", error=True)

    # -- actions ----------------------------------------------------------

    def action_pick(self) -> None:
        self._resolve_choice(self._highlighted_candidate())

    def action_skip(self) -> None:
        self._resolve_choice(_SKIP)

    def action_auto_rest(self) -> None:
        self._auto_rest = True
        self._resolve_choice(self._top_downloadable() or _SKIP)

    def action_edit_query(self) -> None:
        inp = self.query_one("#queryinput", Input)
        inp.value = self._current_wanted.query if self._current_wanted else ""
        inp.display = True
        inp.focus()

    async def action_quit(self) -> None:
        if self.engine is not None:
            try:
                await self.engine.stop()
            except Exception:  # noqa: BLE001
                pass
        self.exit()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "candidates":
            row = event.cursor_row if event.cursor_row is not None else 0
            if 0 <= row < len(self._current_candidates):
                self._resolve_choice(self._current_candidates[row])

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "queryinput":
            event.input.display = False
            query = event.value.strip()
            self.query_one("#candidates", DataTable).focus()
            if query:
                self._resolve_choice(_EditQuery(query))

    # -- status helpers ---------------------------------------------------

    def _update_track_header(
        self, index: int, wanted: WantedTrack, *, searching: bool, count: int = 0
    ) -> None:
        total = len(self.want_list)
        suffix = "searching…" if searching else f"{count} candidates"
        self.query_one("#track", Static).update(
            f"Track {index + 1}/{total}:  {wanted.display}    [{suffix}]"
        )

    def _set_status(self, text: str, *, error: bool = False) -> None:
        self.last_status = text
        widget = self.query_one("#status", Static)
        widget.update(f"[red]{text}[/red]" if error else text)

    def _refresh_status(self) -> None:
        s = self.stats
        base = (
            f"done {s['done']}  failed {s['failed']}  skipped {s['skipped']}  "
            f"active {self._active_downloads}"
        )
        if self._all_done:
            base += "  —  all tracks processed; press q to quit when downloads finish"
        self._set_status(base)
