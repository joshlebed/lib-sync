import hashlib
import json
from pathlib import Path

import pytest

from libsync.library import changes, load, scan


@pytest.fixture
def music(tmp_path):
    folder = tmp_path / "music"
    folder.mkdir()
    return folder


def test_offline_unicode(music):
    song = music / "café.MP3"
    song.write_bytes(b"track")
    (music / "song.asd").touch()
    assert scan(music) == {song.name: hashlib.sha256(b"track").hexdigest()}


def test_missing_empty_nested_and_link(music):
    for path in [music, music / "absent"]:
        with pytest.raises(ValueError):
            scan(path)
    (music / "file.wav").touch()
    link = music / "link.wav"
    link.symlink_to("file.wav")
    with pytest.raises(ValueError):
        scan(music)
    link.unlink()
    (music / "nested").mkdir()
    with pytest.raises(ValueError):
        scan(music)


def test_changed_during_scan(music, monkeypatch):
    song = music / "track.mp3"
    song.write_bytes(b"first")
    original = hashlib.file_digest

    def mutate(stream, algorithm):
        result = original(stream, algorithm)
        song.write_bytes(b"changed")
        return result

    monkeypatch.setattr(hashlib, "file_digest", mutate)
    with pytest.raises(ValueError, match="changed"):
        scan(music)


def test_preview():
    base = {"a": "1", "b": "2", "c": "3", "d": "4", "e": "5", "f": "6"}
    left = {"a": "2", "b": "2", "z": "3", "e": "6", "f": "9"}
    right = {"a": "1", "b": "3", "c": "3", "d": "7", "e": "6"}
    assert changes(base, left, right) == {
        "review_local_edit": ["a"],
        "review_server_edit": ["b"],
        "conflict": ["d", "f"],
        "review_local_missing": ["c"],
        "local_add": ["z"],
        "possible_local_rename": ["c -> z"],
    }
    assert changes(base, left, left) == {}


def test_duplicate_bytes_not_paired():
    assert "possible_server_rename" not in changes(
        {"a": "x", "b": "x"}, {"a": "x", "b": "x"}, {"c": "x"}
    )


@pytest.mark.parametrize("files", [{}, {"../escape.wav": "1" * 64}, {"bad.mp3": "oops"}])
def test_invalid(music: Path, files):
    path = music / "manifest"
    path.write_text(json.dumps({"version": 1, "files": files}))
    with pytest.raises(ValueError):
        load(path)


def test_cross_device_collision():
    with pytest.raises(ValueError, match="Ambiguous"):
        changes({}, {"Résumé.mp3": "1"}, {"RÉSUMÉ.MP3": "2"})


def test_interrupted_read(music, monkeypatch):
    (music / "a.mp3").touch()

    def interrupt(*args):
        raise OSError("disconnect")

    monkeypatch.setattr(hashlib, "file_digest", interrupt)
    with pytest.raises(OSError, match="disconnect"):
        scan(music)
