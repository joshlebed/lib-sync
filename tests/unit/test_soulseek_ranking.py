"""Tests for libsync.soulseek.ranking."""

from __future__ import annotations

from factories import make_candidate, make_wanted

from libsync.soulseek.ranking import match_score, rank
from libsync.utils.constants import SOULSEEK_CONFIDENT_MATCH_SCORE


def test_match_score_high_when_title_and_artist_present():
    wanted = make_wanted(artist="Daft Punk", title="Around the World")
    c = make_candidate(filename=r"music\01 Daft Punk - Around the World (Original Mix).flac")
    assert match_score(c, wanted) >= SOULSEEK_CONFIDENT_MATCH_SCORE


def test_match_score_low_for_unrelated_file():
    wanted = make_wanted(artist="Daft Punk", title="Around the World")
    c = make_candidate(filename=r"music\Some Other Song - Whatever.mp3")
    assert match_score(c, wanted) < SOULSEEK_CONFIDENT_MATCH_SCORE


def test_match_score_zero_when_no_title():
    wanted = make_wanted(artist="x", title="")
    assert match_score(make_candidate(), wanted) == 0.0


def test_rank_prefers_lossless_over_mp3_when_match_and_slot_equal():
    wanted = make_wanted()
    flac = make_candidate(
        username="a", filename=r"x\Daft Punk - Around the World.flac", extension="flac"
    )
    mp3 = make_candidate(
        username="b",
        filename=r"x\Daft Punk - Around the World.mp3",
        extension="mp3",
        bitrate=320,
    )
    ranked = rank([mp3, flac], wanted)
    assert ranked[0].username == "a"  # flac first


def test_rank_prefers_free_slot_over_busy_when_match_and_format_equal():
    wanted = make_wanted()
    busy = make_candidate(username="busy", has_free_slots=False)
    free = make_candidate(username="free", has_free_slots=True)
    ranked = rank([busy, free], wanted)
    assert ranked[0].username == "free"


def test_rank_prefers_correct_song_over_available_wrong_song():
    """A confident match (even busy) must beat a non-match with a free slot."""
    wanted = make_wanted(artist="Daft Punk", title="Around the World")
    right_busy = make_candidate(
        username="right",
        filename=r"x\Daft Punk - Around the World.flac",
        has_free_slots=False,
    )
    wrong_free = make_candidate(
        username="wrong",
        filename=r"x\Nickelback - How You Remind Me.flac",
        has_free_slots=True,
    )
    ranked = rank([wrong_free, right_busy], wanted)
    assert ranked[0].username == "right"


def test_rank_sinks_locked_results_to_bottom():
    wanted = make_wanted()
    locked = make_candidate(
        username="locked",
        filename=r"x\Daft Punk - Around the World.flac",
        locked=True,
        has_free_slots=True,
    )
    open_poor = make_candidate(
        username="open",
        filename=r"x\Daft Punk - Around the World.mp3",
        extension="mp3",
        bitrate=128,
        has_free_slots=False,
    )
    ranked = rank([locked, open_poor], wanted)
    assert ranked[-1].username == "locked"


def test_rank_sets_score_on_returned_candidates():
    wanted = make_wanted()
    ranked = rank([make_candidate()], wanted)
    assert ranked[0].score > 0
