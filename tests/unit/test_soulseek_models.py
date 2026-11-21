"""Tests for libsync.soulseek.models (pure, no aioslsk needed)."""

from __future__ import annotations

from types import SimpleNamespace

from libsync.soulseek.models import (
    Candidate,
    DownloadProgress,
    WantedTrack,
    basename,
    extension_of,
    normalize_query,
)


def _attr(key: int, value: int) -> SimpleNamespace:
    return SimpleNamespace(key=key, value=value)


def _file(filename: str, filesize: int = 0, extension: str = "", attributes=None):
    return SimpleNamespace(
        filename=filename, filesize=filesize, extension=extension, attributes=attributes or []
    )


def _result(username="dj", has_free_slots=True, avg_speed=100, queue_size=2):
    return SimpleNamespace(
        username=username, has_free_slots=has_free_slots, avg_speed=avg_speed, queue_size=queue_size
    )


def test_normalize_query_lowercases_strips_punct_and_collapses_ws():
    assert normalize_query("  Daft Punk -  Around   the World!! ") == "daft punk around the world"


def test_basename_handles_windows_and_unix_separators():
    assert basename(r"music\Folder\Song.flac") == "Song.flac"
    assert basename("a/b/c.mp3") == "c.mp3"


def test_extension_of():
    assert extension_of(r"x\y\Song.FLAC") == "flac"
    assert extension_of("noext") == ""


def test_wanted_track_query_key_and_display():
    w = WantedTrack(artist="Daft Punk", title="Around the World")
    assert w.display == "Daft Punk - Around the World"
    assert w.query == "daft punk around the world"
    assert w.key == "daft punk|around the world"


def test_wanted_track_bare_title():
    w = WantedTrack(artist="", title="Some Bootleg")
    assert w.display == "Some Bootleg"
    assert w.query == "some bootleg"


def test_wanted_track_target_filename_sanitizes():
    w = WantedTrack(artist="AC/DC", title="T.N.T")
    assert w.target_filename("mp3") == "AC_DC - T.N.T.mp3"


def test_wanted_track_from_line():
    assert WantedTrack.from_line("  # comment ") is None
    assert WantedTrack.from_line("   ") is None
    w = WantedTrack.from_line("Daft Punk - Around the World", source="list:x")
    assert (w.artist, w.title, w.source) == ("Daft Punk", "Around the World", "list:x")
    bare = WantedTrack.from_line("Just A Title")
    assert (bare.artist, bare.title) == ("", "Just A Title")


def test_candidate_from_search_result_decodes_attributes():
    file = _file(
        r"music\Daft Punk - Around the World.flac",
        filesize=38_000_000,
        extension="flac",
        attributes=[_attr(0, 1411), _attr(1, 428), _attr(4, 44100)],  # bitrate, duration, sr
    )
    c = Candidate.from_search_result(_result(username="dj_mike"), file)
    assert c.username == "dj_mike"
    assert c.basename == "Daft Punk - Around the World.flac"
    assert c.extension == "flac"
    assert c.is_lossless is True
    assert c.bitrate == 1411
    assert c.duration_s == 428
    assert c.sample_rate == 44100
    assert c.has_free_slots is True
    assert c.queue_length == 2
    assert c.locked is False


def test_candidate_extension_falls_back_to_filename_when_missing():
    file = _file(r"x\Song.mp3", extension="", attributes=[_attr(0, 320)])
    c = Candidate.from_search_result(_result(), file, locked=True)
    assert c.extension == "mp3"
    assert c.is_lossless is False
    assert c.locked is True


def test_candidate_handles_tuple_attributes():
    file = _file("x/Song.mp3", attributes=[(0, 256)])
    c = Candidate.from_search_result(_result(), file)
    assert c.bitrate == 256


def test_candidate_dict_roundtrip():
    c = Candidate(
        username="u",
        filename="a/b.mp3",
        filesize=100,
        extension="mp3",
        bitrate=320,
        score=0.9,
    )
    assert Candidate.from_dict(c.to_dict()) == c


def test_download_progress_pct():
    assert DownloadProgress("downloading", 500, 1000).pct == 0.5
    assert DownloadProgress("queued", 0, None).pct == 0.0
    assert DownloadProgress("done", 2000, 1000).pct == 1.0  # clamped
