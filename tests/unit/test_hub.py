"""A disposable loopback hub never opens production data or Spotify."""

import gzip
import hashlib
import io
import json
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
import requests

from libsync.hub import Hub, Problem, make_server

SAMPLE = b"audio" * 205_000
SHA = hashlib.sha256(SAMPLE).hexdigest()
BLOB = "/blobs/" + SHA
TRACK = {"sha256": SHA, "name": "café.mp3", "tags": {"style": "house"}}
UID = str(uuid4())


@pytest.fixture
def hub(tmp_path):
    return Hub(tmp_path / "local-hub")


@pytest.fixture
def request_hub(hub):
    with make_server(hub, "test-only") as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:

            def send(method, path, **kwargs):
                with requests.Session() as client:
                    client.trust_env = False
                    client.headers["Authorization"] = "Bearer test-only"
                    return client.request(
                        method, f"http://127.0.0.1:{server.server_port}" + path, timeout=5, **kwargs
                    )

            yield send
        finally:
            server.shutdown()
            thread.join()


def test_upload_verify_range_and_retry(request_hub, hub):
    call = request_hub
    assert call("GET", "/state", headers={"Authorization": ""}).status_code == 401
    assert call("PUT", BLOB, data=b"not the promised file").status_code == 400
    assert call("HEAD", BLOB).status_code == 404
    assert call("PUT", BLOB, data=SAMPLE).json() == {"size": len(SAMPLE), "sha256": SHA}
    inode = hub.blob(SHA).stat().st_ino
    assert call("PUT", BLOB, data=SAMPLE).ok
    assert hub.blob(SHA).stat().st_ino == inode
    assert int(call("HEAD", BLOB).headers["Content-Length"]) == len(SAMPLE)
    assert call("GET", BLOB).content == SAMPLE
    suffix = call("GET", BLOB, headers={"Range": "bytes=1024000-"})
    assert suffix.status_code == 206 and suffix.content == SAMPLE[1024000:]
    assert call("GET", BLOB, headers={"Range": f"bytes={len(SAMPLE)}-"}).status_code == 416


def test_interrupted_upload(hub):
    with pytest.raises(ValueError):
        hub.upload(SHA, io.BytesIO(SAMPLE[:-1]), len(SAMPLE))
    assert not list(hub.blobs.iterdir())


def test_snapshots_and_recovery(request_hub, hub, tmp_path):
    call = request_hub
    first = call("GET", "/state").json()
    assert first == {"hub": hub.id, "revision": 0, "tracks": {}}
    submit = dict(first, device="device", tracks={UID: TRACK})
    assert call("POST", "/commit", json=submit).status_code == 404
    assert call("PUT", BLOB, data=SAMPLE).ok
    added = call("POST", "/commit", json=submit).json()
    assert added["revision"] == 1 and added["tracks"] == {UID: TRACK}
    assert call("POST", "/commit", json=submit).status_code == 409
    assert call("POST", "/commit", json=dict(added, device="device")).json() == added
    removed = call("POST", "/commit", json=dict(added, tracks={}, device="B")).json()
    assert removed["revision"] == 2 and removed["tracks"] == {}
    assert call("GET", "/state/1").json() == added
    assert call("GET", "/state/3").status_code == 404
    assert call("GET", "/backup?revision=3").status_code == 404
    assert call("GET", BLOB).content == SAMPLE
    assert [item["revision"] for item in call("GET", "/history").json()] == [2, 1]
    previous = json.loads(gzip.decompress(call("GET", "/backup?revision=1").content))
    assert [item["revision"] for item in previous["states"]] == [0, 1]
    archive = tmp_path / "backup.json.gz"
    archive.write_bytes(call("GET", "/backup").content)
    target = Hub(tmp_path / "recovered")
    with pytest.raises(Problem):
        target.restore(archive)
    assert target.state()["revision"] == 0
    shutil.copyfile(hub.blob(SHA), target.blobs / SHA)
    target.restore(archive)
    assert Hub(target.root).state() == removed
    assert target.state(1) == added
    assert target.history() == hub.history()
    with pytest.raises(ValueError, match="empty"):
        target.restore(archive)


def test_racing_commits(request_hub, hub):
    hub.upload(SHA, io.BytesIO(SAMPLE), len(SAMPLE))
    change = dict(hub.state(), device="one", tracks={UID: TRACK})

    def commit(device):
        return request_hub("POST", "/commit", json=dict(change, device=device)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(commit, ["a", "b"])) == [200, 409]
    assert len(hub.history()) == 1


@pytest.mark.parametrize(
    "invalid",
    [
        {"not-a-uuid": TRACK},
        {UID: dict(TRACK, name="../audio.mp3")},
        {UID: dict(TRACK, name="file.sh")},
        {UID: dict(TRACK, name="hidden/moved.wav")},
        {UID: dict(TRACK, name="file.wav\x00")},
        {UID: dict(TRACK, sha256="invalid")},
        {UID: dict(TRACK, tags={"bad": None})},
        {UID: TRACK, str(uuid4()): dict(TRACK, name="CAFE\u0301.mp3")},
    ],
)
def test_invalid_commit_rejected(hub, invalid):
    with pytest.raises(ValueError):
        hub.commit(dict(hub.state(), tracks=invalid, device="test"))
    assert hub.history() == []


def test_damaged_history_rolls_back(hub, tmp_path):
    hub.upload(SHA, io.BytesIO(SAMPLE), len(SAMPLE))
    hub.commit(dict(hub.state(), tracks={UID: TRACK}, device="demo"))
    stream = io.BytesIO()
    hub.backup(stream)
    damaged = tmp_path / "broken.gz"
    damaged.write_bytes(stream.getvalue()[:-5])
    copy = Hub(tmp_path / "copy")
    shutil.copyfile(hub.blob(SHA), copy.blobs / SHA)
    first = copy.state()
    with pytest.raises(EOFError):
        copy.restore(damaged)
    assert Hub(copy.root).state() == first


def test_existing_bytes_never_overwritten(hub):
    path = hub.blobs / SHA
    path.write_bytes(b"different")
    with pytest.raises(Problem, match="Corrupt"):
        hub.upload(SHA, io.BytesIO(SAMPLE), len(SAMPLE))
    assert path.read_bytes() == b"different"


def test_wrong_hub(hub):
    with pytest.raises(Problem, match="Library changed"):
        hub.commit(dict(hub.state(), hub=str(uuid4()), device="other"))


def test_corrupt_inactive_blob_cannot_be_reintroduced(hub):
    hub.upload(SHA, io.BytesIO(SAMPLE), len(SAMPLE))
    original = hub.commit(dict(hub.state(), tracks={UID: TRACK}, device="demo"))
    empty = hub.commit(dict(original, tracks={}, device="demo"))
    hub.blob(SHA).write_bytes(b"broken")
    with pytest.raises(Problem, match="Corrupt"):
        hub.commit(dict(empty, tracks={UID: TRACK}, device="demo"))
    assert hub.state() == empty
