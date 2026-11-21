"""CSV audit trail of Soulseek download decisions.

Every run appends rows to ``~/.libsync/data/libsync_soulseek_log.csv`` recording
what was wanted, what was chosen, and how it turned out — for auditing and so
future runs can see what already happened. Mirrors libsync's existing CSV-trail
convention (see ``db_write_operations``).
"""

from __future__ import annotations

import csv
import logging
import os
from datetime import datetime

from libsync.soulseek.models import Candidate, DownloadProgress, WantedTrack
from libsync.utils.filepath_utils import get_soulseek_log_csv_path

logger = logging.getLogger("libsync")

_FIELDS = [
    "timestamp",
    "artist",
    "title",
    "source",
    "status",
    "username",
    "filename",
    "score",
    "size_mb",
    "dest",
    "fail_reason",
]


def record(
    wanted: WantedTrack,
    candidate: Candidate | None,
    result: DownloadProgress | None,
    dest: str | None,
) -> None:
    """Append one decision row. ``candidate``/``result`` may be None (no match)."""
    path = get_soulseek_log_csv_path()
    is_new = not os.path.exists(path)
    row = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "artist": wanted.artist,
        "title": wanted.title,
        "source": wanted.source,
        "status": result.status if result else ("no_results" if candidate is None else "pending"),
        "username": candidate.username if candidate else "",
        "filename": candidate.filename if candidate else "",
        "score": f"{candidate.score:.3f}" if candidate else "",
        "size_mb": f"{candidate.size_mb:.1f}" if candidate else "",
        "dest": dest or "",
        "fail_reason": (result.fail_reason or "") if result else "",
    }
    try:
        with open(path, "a", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=_FIELDS)
            if is_new:
                writer.writeheader()
            writer.writerow(row)
    except OSError as exc:  # auditing must never crash the run
        logger.warning(f"Failed to write Soulseek audit row: {exc}")
