"""Tests for libsync.soulseek.sources."""

from __future__ import annotations

from libsync.soulseek import sources
from libsync.soulseek.models import WantedTrack


def test_from_query_artist_title():
    out = sources.from_query("Daft Punk - Around the World")
    assert out == [WantedTrack("Daft Punk", "Around the World", source="query")]


def test_from_query_bare_title():
    out = sources.from_query("Some Bootleg")
    assert out[0].artist == "" and out[0].title == "Some Bootleg"


def test_from_query_blank_returns_empty():
    assert sources.from_query("   ") == []


def test_from_file_txt(tmp_path):
    f = tmp_path / "want.txt"
    f.write_text(
        "# my wishlist\nDaft Punk - Around the World\nJustice - Genesis\n\nBare Title\n",
        encoding="utf-8",
    )
    out = sources.from_file(str(f))
    assert [w.display for w in out] == [
        "Daft Punk - Around the World",
        "Justice - Genesis",
        "Bare Title",
    ]
    assert out[0].source == "list:want.txt"


def test_from_file_csv_artist_title(tmp_path):
    f = tmp_path / "want.csv"
    f.write_text("artist,title\nDaft Punk,Around the World\nJustice,Genesis\n", encoding="utf-8")
    out = sources.from_file(str(f))
    assert [(w.artist, w.title) for w in out] == [
        ("Daft Punk", "Around the World"),
        ("Justice", "Genesis"),
    ]


def test_from_file_csv_song_title_column(tmp_path):
    f = tmp_path / "want.csv"
    f.write_text("Artist,Song title\nFoo,Bar\n", encoding="utf-8")
    out = sources.from_file(str(f))
    assert (out[0].artist, out[0].title) == ("Foo", "Bar")


def test_filter_already_downloaded(tmp_path):
    have = WantedTrack("Daft Punk", "Around the World")
    need = WantedTrack("Justice", "Genesis")
    # A file matching the 'have' track's stem already exists (any extension).
    (tmp_path / f"{have.target_stem}.mp3").write_bytes(b"x")
    pending, skipped = sources.filter_already_downloaded([have, need], str(tmp_path))
    assert pending == [need]
    assert skipped == [have]


def test_dedupe_preserves_order_and_drops_dupes():
    a = WantedTrack("Daft Punk", "Around the World")
    b = WantedTrack("daft punk", "around the world")  # same key, different case
    c = WantedTrack("Justice", "Genesis")
    assert sources.dedupe([a, b, c]) == [a, c]
