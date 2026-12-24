"""Exercise the recovery import on a disposable library."""

import hashlib
import json
import unicodedata

import pytest

from libsync.hub import Hub
from libsync.seed import read_kit, seed


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checksums(kit):
    values = {p.name: sha(p.read_bytes()) for p in kit.iterdir() if p.name != "checks.json"}
    (kit / "checks.json").write_text(json.dumps(values))


@pytest.fixture
def library(tmp_path):
    kit, audio = tmp_path / "kit", tmp_path / "audio"
    kit.mkdir()
    audio.mkdir()
    files = {
        "Café.mp3": b"identical",
        "second.mp3": b"identical",
        "candidate.flac": b"flac",
        "pending.mp3": b"review",
    }
    for name, data in files.items():
        (audio / name).write_bytes(data)
    (audio / "candidate.mp3").write_bytes(b"converted")
    (audio / "unrelated.mp3").write_bytes(b"other")
    manifest = {unicodedata.normalize("NFD", name): sha(data) for name, data in files.items()}
    (kit / "audio.json").write_text(json.dumps(manifest))
    (kit / "library.xml").write_text("""<DJ_PLAYLISTS>
      <COLLECTION Entries="3">
        <TRACK TrackID="10" Location="file://localhost/collection/Caf%C3%A9.mp3"
               Rating="204" Name="Hello" Tonality="1B" Comments="house" Artist="Test">
          <TEMPO Inizio="1.2" Bpm="121"/><TEMPO Inizio="2"/>
          <POSITION_MARK Type="0" Start="3"/>
        </TRACK>
        <TRACK TrackID="11" Location="file://localhost/collection/second.mp3"/>
        <TRACK TrackID="12" Location="file://localhostsoundcloud:tracks:123"/>
      </COLLECTION>
      <PLAYLISTS><NODE Type="0" Name="ROOT"><NODE Type="0" Name="Folder">
        <NODE Type="1" KeyType="0" Name="Set" Entries="4">
          <TRACK Key="11"/><TRACK Key="12"/><TRACK Key="10"/><TRACK Key="11"/>
        </NODE>
        <NODE Type="1" KeyType="0" Name="Empty" Entries="0"/>
      </NODE></NODE></PLAYLISTS>
    </DJ_PLAYLISTS>""")
    (kit / "libsync_song_mapping_cache.csv").write_text(
        "Rekordbox id,Spotify URI,Extra\n10,libsync:NOT_ON_SPOTIFY,yes\n11,spotify:track:test,no\n"
    )
    (kit / "libsync_spotify_playlist_mapping_cache.csv").write_text(
        "Rekordbox playlist name,Spotify playlist id\nSet,abc\n"
    )
    checksums(kit)
    return kit, audio, Hub(tmp_path / "hub")


def test_seed_and_reopen(library, monkeypatch):
    kit, audio, hub = library
    monkeypatch.setenv("LIBSYNC_CONVERTED_SHA256", sha(b"converted"))
    originals = {p: p.read_bytes() for p in [*kit.iterdir(), *audio.iterdir()]}
    result = seed(kit, audio, hub)
    assert result["revision"] == 1
    assert Hub(hub.root).state() == result
    tracks = result["tracks"]
    assert tracks.keys() == read_kit(kit)[0].keys()
    ids = {item["name"]: key for key, item in tracks.items()}
    assert set(ids) == {"Café.mp3", "second.mp3", "candidate.mp3", "pending.mp3"}
    a, b = ids["Café.mp3"], ids["second.mp3"]
    assert a != b and tracks[a]["sha256"] == tracks[b]["sha256"]
    tags = tracks[a]["tags"]
    assert tags["spotify"] == "libsync:NOT_ON_SPOTIFY"
    assert tags["rating"] == "4"
    assert json.loads(tags["mapping"])["Extra"] == "yes"
    assert json.loads(tags["attributes"])["Rating"] == "204"
    assert json.loads(tags["tempo"]) == [{"Inizio": "1.2", "Bpm": "121"}, {"Inizio": "2"}]
    assert json.loads(tags["cues"]) == [{"Type": "0", "Start": "3"}]
    assert json.loads(tracks[b]["tags"]["playlists"]) == ["Folder / Set"]
    catalog = json.loads((hub.root / "catalog.json").read_text())
    assert [p["ids"] for p in catalog["playlists"]] == [[b, a, b], []]
    assert catalog["playlist_mappings"][0]["Spotify playlist id"] == "abc"
    assert [i["tags"].get("review") for i in tracks.values()].count("pending") == 2
    converted = tracks[ids["candidate.mp3"]]
    assert converted["tags"]["source_sha256"] == sha(b"flac")
    assert hub.blob(converted["sha256"]).read_bytes() == b"converted"
    with pytest.raises(ValueError, match="empty hub"):
        seed(kit, audio, hub)
    assert hub.state() == result
    assert all(path.read_bytes() == data for path, data in originals.items())


@pytest.mark.parametrize(
    "fault", ["checksum", "playlist", "mp3", "flac", "converted", "symlink", "catalog"]
)
def test_failed_import_publishes_no_revision(library, monkeypatch, fault):
    kit, audio, hub = library
    if fault == "checksum":
        (kit / "libsync_song_mapping_cache.csv").write_text("truncated")
    elif fault == "playlist":
        xml = kit / "library.xml"
        xml.write_text(xml.read_text().replace('Key="12"', 'Key="90"'))
        checksums(kit)
    elif fault == "mp3":
        (audio / "second.mp3").write_bytes(b"changed")
    elif fault == "flac":
        (audio / "candidate.flac").write_bytes(b"changed")
    elif fault == "converted":
        monkeypatch.setenv("LIBSYNC_CONVERTED_SHA256", sha(b"other"))
    elif fault == "symlink":
        (audio / "link.mp3").symlink_to(audio / "second.mp3")
    elif fault == "catalog":
        (hub.root / "catalog.json").write_text("existing")
    with pytest.raises(ValueError):
        seed(kit, audio, hub)
    assert hub.state()["revision"] == 0
    if fault == "catalog":
        assert (hub.root / "catalog.json").read_text() == "existing"
    else:
        assert not (hub.root / "catalog.json").exists()


def test_playlist_archive_roundtrip(library, tmp_path):
    kit, audio, hub = library
    first = seed(kit, audio, hub)
    hub.commit({**first, "device": "test", "tracks": {}})
    archive = tmp_path / "history.gz"
    with archive.open("wb") as stream:
        hub.backup(stream)
    restored = Hub(tmp_path / "restored")
    for blob in hub.blobs.iterdir():
        (restored.blobs / blob.name).write_bytes(blob.read_bytes())
    restored.restore(archive)
    assert restored.state(1) == first
    assert restored.state() == hub.state()
    assert (restored.root / "catalog.json").read_bytes() == (hub.root / "catalog.json").read_bytes()


def test_wrong_membership_stops_backup(library, tmp_path):
    kit, audio, hub = library
    seed(kit, audio, hub)
    path = hub.root / "catalog.json"
    catalog = json.loads(path.read_text())
    catalog["playlists"][0]["ids"] = []
    path.write_text(json.dumps(catalog))
    with (
        (tmp_path / "backup.gz").open("wb") as stream,
        pytest.raises(ValueError, match="membership"),
    ):
        hub.backup(stream)
    path.unlink()
    with (tmp_path / "backup.gz").open("wb") as stream, pytest.raises(ValueError, match="Missing"):
        hub.backup(stream)
