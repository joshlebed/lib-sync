"""Headless (--auto / non-TTY) runner: search, auto-pick the best candidate,
download with a progress bar, and record the decision.

Engine-agnostic: takes any object with the ``SoulSeekEngine`` async API
(``search_candidates``, ``download``, ``kicked``), so it's testable with a fake.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from tqdm import tqdm

from libsync.soulseek import audit
from libsync.soulseek.models import Candidate, DownloadProgress, WantedTrack
from libsync.utils.filepath_utils import get_soulseek_download_dir

logger = logging.getLogger("libsync")


def _fmt(candidate: Candidate) -> str:
    quality = (
        "FLAC" if candidate.is_lossless else (f"{candidate.bitrate}k" if candidate.bitrate else "?")
    )
    slot = "free" if candidate.has_free_slots else f"q={candidate.queue_length}"
    return f"{candidate.extension} {quality} {candidate.size_mb:.1f}MB {slot} score={candidate.score:.2f}"


async def run_auto(
    want_list: list[WantedTrack],
    engine: Any,
    *,
    download_dir: str | None = None,
    max_attempts: int = 3,
    timeout_s: float = 180,
    progress_bars: bool = True,
) -> dict[str, int]:
    """Download the best available candidate for each wanted track, no prompts."""
    download_dir = download_dir or str(get_soulseek_download_dir())
    os.makedirs(download_dir, exist_ok=True)
    summary = {"done": 0, "failed": 0, "skipped": 0}

    for i, wanted in enumerate(want_list, 1):
        if getattr(engine, "kicked", False):
            print("Session ended (logged in elsewhere); stopping.")
            break

        print(f"[{i}/{len(want_list)}] {wanted.display}")
        candidates = await engine.search_candidates(wanted)
        downloadable = [c for c in candidates if not c.locked]
        if not downloadable:
            print("   no downloadable results")
            audit.record(wanted, None, None, None)
            summary["skipped"] += 1
            continue

        result: DownloadProgress | None = None
        for candidate in downloadable[:max_attempts]:
            dest = os.path.join(download_dir, wanted.target_filename(candidate.extension))
            print(f"   -> {candidate.username} | {candidate.basename}  ({_fmt(candidate)})")
            result = await _download(engine, candidate, dest, wanted, timeout_s, progress_bars)
            audit.record(wanted, candidate, result, dest)
            if result.status == "done":
                print(f"   done: {dest}")
                break
            print(f"   {result.status}" + (f": {result.fail_reason}" if result.fail_reason else ""))

        if result and result.status == "done":
            summary["done"] += 1
        else:
            summary["failed"] += 1

    print(
        f"\nSummary: {summary['done']} downloaded, "
        f"{summary['failed']} failed, {summary['skipped']} with no results"
    )
    return summary


async def _download(
    engine: Any,
    candidate: Candidate,
    dest: str,
    wanted: WantedTrack,
    timeout_s: float,
    progress_bars: bool,
) -> DownloadProgress:
    if not progress_bars:
        return await engine.download(candidate, dest, timeout_s=timeout_s)

    bar = tqdm(
        total=candidate.filesize or None,
        unit="B",
        unit_scale=True,
        unit_divisor=1024,
        desc=wanted.target_stem[:30],
        leave=False,
    )

    def progress(snapshot: DownloadProgress) -> None:
        if snapshot.filesize:
            bar.total = snapshot.filesize
        bar.n = snapshot.bytes_transferred
        bar.refresh()

    try:
        return await engine.download(candidate, dest, progress=progress, timeout_s=timeout_s)
    finally:
        bar.close()
