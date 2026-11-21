"""Input adapters that produce a want-list of tracks to download.

Phase 2 ships the two source-agnostic adapters (a single ``--query`` and a list
file) plus dedupe against what's already on disk. Rekordbox/Spotify/sync-missing
adapters are a later phase and slot in here behind the same ``list[WantedTrack]``
contract.
"""

from __future__ import annotations

import csv
import glob
import logging
import os

from libsync.soulseek.models import WantedTrack

logger = logging.getLogger("libsync")


def from_query(query: str) -> list[WantedTrack]:
    """A single ``WantedTrack`` from an ``Artist - Title`` (or bare title) string."""
    wanted = WantedTrack.from_line(query, source="query")
    return [wanted] if wanted else []


def from_file(path: str) -> list[WantedTrack]:
    """Parse a ``.txt`` (one ``Artist - Title`` per line) or ``.csv`` want-list.

    CSV files are read with a header; the artist column may be named ``artist``
    and the title column ``title`` or ``song title`` (case-insensitive). Anything
    else is treated as a plain text list.
    """
    source = f"list:{os.path.basename(path)}"
    if path.lower().endswith(".csv"):
        return _from_csv(path, source)

    out: list[WantedTrack] = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            wanted = WantedTrack.from_line(line, source=source)
            if wanted:
                out.append(wanted)
    logger.info(f"Loaded {len(out)} wanted tracks from {path}")
    return out


def _from_csv(path: str, source: str) -> list[WantedTrack]:
    out: list[WantedTrack] = []
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        cols = {(name or "").strip().lower(): name for name in (reader.fieldnames or [])}
        artist_col = cols.get("artist")
        title_col = cols.get("title") or cols.get("song title") or cols.get("song_title")
        if not title_col:
            raise ValueError(f"CSV {path} needs at least a 'title' (or 'song title') column")
        for row in reader:
            title = (row.get(title_col) or "").strip()
            if not title:
                continue
            artist = (row.get(artist_col) or "").strip() if artist_col else ""
            out.append(WantedTrack(artist=artist, title=title, source=source))
    logger.info(f"Loaded {len(out)} wanted tracks from {path}")
    return out


def filter_already_downloaded(
    want_list: list[WantedTrack], download_dir: str
) -> tuple[list[WantedTrack], list[WantedTrack]]:
    """Split a want-list into (still-needed, already-on-disk).

    A track counts as already downloaded if a file matching its target stem
    (any extension) exists in ``download_dir``.
    """
    pending: list[WantedTrack] = []
    skipped: list[WantedTrack] = []
    for wanted in want_list:
        pattern = os.path.join(glob.escape(download_dir), glob.escape(wanted.target_stem) + ".*")
        if glob.glob(pattern):
            skipped.append(wanted)
        else:
            pending.append(wanted)
    return pending, skipped


def dedupe(want_list: list[WantedTrack]) -> list[WantedTrack]:
    """Drop duplicate wanted tracks (by normalized artist|title), preserving order."""
    seen: set[str] = set()
    out: list[WantedTrack] = []
    for wanted in want_list:
        if wanted.key not in seen:
            seen.add(wanted.key)
            out.append(wanted)
    return out
