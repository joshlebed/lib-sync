"""Rank Soulseek candidates against a desired track.

Reuses libsync's existing fuzzy-match helpers (``get_string_similarity``,
``remove_accents``, ``remove_suffixes``, ``strip_punctuation``) so matching stays
consistent with the Spotify flow and we add no new dependency. On top of the
text match we layer Soulseek-specific quality/availability signals.
"""

from __future__ import annotations

import logging
from dataclasses import replace

from libsync.soulseek.models import Candidate, WantedTrack
from libsync.utils.constants import SOULSEEK_CONFIDENT_MATCH_SCORE
from libsync.utils.similarity_utils import get_string_similarity, remove_accents
from libsync.utils.string_utils import remove_suffixes, strip_punctuation

logger = logging.getLogger("libsync")


def _normalize(text: str) -> str:
    return str(remove_accents(strip_punctuation(remove_suffixes(text.lower())))).strip()


def match_score(candidate: Candidate, wanted: WantedTrack) -> float:
    """Text-match quality in [0, 1] of a candidate filename vs the wanted track.

    Soulseek filenames embed artist/title in arbitrary, noisy formats (track
    numbers, mix tags, folder cruft), so substring presence of the normalized
    title/artist is the dominant signal, with fuzzy ratio as partial credit.
    """
    name = _normalize(candidate.basename)
    title = _normalize(wanted.title)
    artist = _normalize(wanted.artist)

    if not title:
        return 0.0

    title_present = title in name
    artist_present = bool(artist) and artist in name
    fuzzy = max(
        get_string_similarity(title, name),
        get_string_similarity(f"{artist} {title}".strip(), name),
    )

    # Weighting: title presence dominates, artist presence confirms, fuzzy fills in.
    score = 0.6 * title_present + 0.3 * (artist_present or not artist) + 0.1 * fuzzy
    return round(min(1.0, score), 4)


def _format_rank(candidate: Candidate) -> int:
    """Higher is better: lossless > 320k mp3 > 256k mp3 > everything else."""
    if candidate.is_lossless:
        return 3
    bitrate = candidate.bitrate or 0
    if candidate.extension == "mp3" and bitrate >= 320:
        return 2
    if candidate.extension == "mp3" and bitrate >= 256:
        return 1
    return 0


def _sort_key(candidate: Candidate) -> tuple[object, ...]:
    """Descending sort key (used with ``reverse=True``).

    Priority (correctness first, then availability, then quality):
    downloadable (not locked) > confident match (right song) > free upload slot >
    format/quality (FLAC > 320 > 256 > other) > finer match score >
    faster uploader > shorter queue > bitrate. Tunable; the user always reviews
    the ranked list before downloading.
    """
    return (
        not candidate.locked,
        candidate.score >= SOULSEEK_CONFIDENT_MATCH_SCORE,
        candidate.has_free_slots,
        _format_rank(candidate),
        candidate.score,
        candidate.avg_speed // (256 * 1024),  # quantize to ~256 KB/s buckets
        -candidate.queue_length,  # shorter queue ranks higher
        candidate.bitrate or 0,
    )


def rank(candidates: list[Candidate], wanted: WantedTrack) -> list[Candidate]:
    """Return candidates scored against ``wanted`` and sorted best-first."""
    scored = [replace(c, score=match_score(c, wanted)) for c in candidates]
    scored.sort(key=_sort_key, reverse=True)
    return scored
