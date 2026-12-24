"""Explicit laptop sync against a dedicated workspace or verified attached library."""

import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import requests

from libsync.hub import _validate, backup_states
from libsync.library import AUDIO, scan
from libsync.merge import plan, resolve


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular file")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def managed(data, tracks):
    """Keep non-MP3s and pending/dismissed candidates on the hub, outside sync."""
    if not data.get("attached"):
        return tracks
    return {
        uid: t
        for uid, t in tracks.items()
        if t["name"].lower().endswith(".mp3") and t["tags"].get("review") in (None, "approved")
    }


def initialize(root: Path, device: str, port: int, *, attached=None, state=None):
    if not device.strip() or len(device) > 64 or not 0 < port < 65536:
        raise ValueError("Invalid device or port")
    root.mkdir(mode=0o700)
    for child in ("Music", "blobs", "history", "backups"):
        (root / child).mkdir(mode=0o700)
    with contextlib.closing(sqlite3.connect(root / "client.db")) as db:
        db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        stats = (attached or root / "Music").stat()
        for key, value in dict(
            device=device,
            port=port,
            folder_id=[stats.st_dev, stats.st_ino],
            state=state,
            attached=str(attached) if attached else None,
            tags={},
            pending=None,
            log=[],
            last_backup=None,
        ).items():
            db.execute("INSERT INTO settings VALUES (?,?)", (key, json.dumps(value)))
        db.commit()


class Client:
    def __init__(self, root: Path, token: str):
        self.root = root.absolute()
        self.music = self.root / "Music"
        self.token = token
        self.db = self.root / "client.db"
        for name in ("Music", "blobs", "backups", "history"):
            child = self.root / name
            if child.is_symlink() or not child.is_dir():
                raise ValueError("Missing workspace directory")
        if self.root.is_symlink() or not self.db.is_file() or self.db.is_symlink():
            raise ValueError("Initialize a new workspace first")

        settings = self.read()
        self.port = settings["port"]
        self._spelling = {}
        self._sources = {}
        self._local_mp3 = {}
        if settings.get("attached"):
            self.music = Path(settings["attached"])
            self._check_folder(settings)

    @contextlib.contextmanager
    def locked(self):
        with (self.root / "sync.lock").open("ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def read(self):
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            return {k: json.loads(v) for k, v in db.execute("SELECT key,value FROM settings")}

    def save(self, **updates):
        with contextlib.closing(sqlite3.connect(self.db)) as db, db:
            db.executemany(
                "UPDATE settings SET value=? WHERE key=?",
                [(json.dumps(v), k) for k, v in updates.items()],
            )

    def request(self, method, path, *, allow_range_error=False, **kwargs):
        if not self.token:
            raise ValueError("Set LIBSYNC_HUB_TOKEN before connecting")
        url = f"http://127.0.0.1:{self.port}{path}"
        with requests.Session() as s:
            s.trust_env = False
            response = s.request(
                method,
                url,
                headers={**kwargs.pop("headers", {}), "Authorization": "Bearer " + self.token},
                timeout=(4, 120),
                allow_redirects=False,
                **kwargs,
            )
            if allow_range_error and response.status_code == 416:
                return response
            if response.status_code == 409:
                raise ValueError("Server changed. Scan again.")
            if not 200 <= response.status_code < 300:
                raise ValueError(f"Server returned {response.status_code}. Review the connection.")
            return response

    def status(self):
        data = self.read()
        state = data["state"]
        log = data["log"]
        return dict(
            device=data["device"],
            folder=str(self.music),
            server=f"127.0.0.1:{data['port']}",
            last_sync=log[0]["at"] if log else None,
            last_backup=data["last_backup"],
            tracks=len(managed(data, state["tracks"])) if state else 0,
            history=log[:50],
            pending=bool(data["pending"]),
        )

    def _check_folder(self, data):
        info = self.music.stat()
        if [info.st_dev, info.st_ino] != data["folder_id"] or self.music.is_symlink():
            raise ValueError("Music directory changed. Check workspace before continuing.")
        if data.get("attached") and (
            self.music.resolve() != self.music or str(self.music) != data["attached"]
        ):
            raise ValueError("Attached path changed")

    def inventory(self, data, *, allow_empty=False):
        self._check_folder(data)
        if (allow_empty or not (data["state"] or {}).get("tracks")) and not any(
            p.suffix.lower() in AUDIO or p.is_symlink() or not p.is_file()
            for p in self.music.iterdir()
        ):
            return {}
        files = scan(self.music)
        if not data.get("attached"):
            return files
        self._check_folder(data)
        self._sources = {sha: self.music / n for n, sha in files.items()}
        self._spelling = {unicodedata.normalize("NFC", n): n for n in files}
        tracks = data["state"]["tracks"]
        visible = managed(data, tracks)
        ignored = {t["name"].casefold() for uid, t in tracks.items() if uid not in visible}
        self._local_mp3 = {
            name: files[actual]
            for name, actual in self._spelling.items()
            if name.lower().endswith(".mp3")
        }
        return {
            name: sha for name, sha in self._local_mp3.items() if name.casefold() not in ignored
        }

    def _check_review(self, data, current):
        if not data.get("attached"):
            return
        prior = data["state"]["tracks"]
        active = managed(data, prior)
        hidden = {uid: t for uid, t in prior.items() if uid not in active}
        reserved = {t["name"] for t in hidden.values()}
        known = {t["name"] for t in active.values()} | reserved
        pending_hashes = {t["sha256"] for t in hidden.values()}
        if any(
            name not in known and sha in pending_hashes for name, sha in self._local_mp3.items()
        ):
            raise ValueError("Possible renamed review item. Check the queue before syncing.")
        for uid, t in hidden.items():
            remote = current["tracks"].get(uid)
            if not remote or remote["name"] != t["name"] or remote["sha256"] != t["sha256"]:
                raise ValueError("A review item changed identity. Inspect the queue first.")
            if (
                remote["tags"].get("review") == "approved"
                and self._local_mp3.get(t["name"], t["sha256"]) != t["sha256"]
            ):
                raise ValueError("Approved file differs on disk. Preserved both copies.")

    def _path(self, name):
        return self.music / self._spelling.get(name, name)

    def tag(self, track, key, value):
        with self.locked():
            data = self.read()
            if (
                data["pending"]
                or track not in managed(data, (data["state"] or {}).get("tracks", {}))
                or (data.get("attached") and key == "review")
                or not key.strip()
            ):
                raise ValueError("Select a synced track and a tag")
            data["tags"].setdefault(track, {})[key] = value
            self.save(tags=data["tags"])

    def check_lineage(self, prior, current):
        if not prior:
            return
        if prior["hub"] != current["hub"] or prior["revision"] > current["revision"]:
            raise ValueError("Different or older server. Check recovery data first.")
        ancestor = (
            current
            if prior["revision"] == current["revision"]
            else self.request("GET", f"/state/{prior['revision']}").json()
        )
        if ancestor != prior:
            raise ValueError("Divergent server history. Compare recovery copies before syncing.")

    def preview(self, *, media=None):
        with self.locked():
            data = self.read()
            if data["pending"]:
                raise ValueError("Interrupted sync. Run the resume command first.")
            current = self.request("GET", "/state").json()
            prior = data["state"]
            self.check_lineage(prior, current)
            local = self.inventory(data)
            self._check_review(data, current)
            base = managed(data, prior["tracks"] if prior else {})
            remote_tracks = managed(data, current["tracks"])
            if base.keys() & (current["tracks"].keys() - remote_tracks.keys()):
                raise ValueError(
                    "A managed track left the approved library. Check its review status."
                )
            items = plan(base, local, remote_tracks, local_tags=data["tags"])
            if media is not None:
                remote = {
                    t["name"]: t["sha256"] for t in remote_tracks.values() if t["name"] not in local
                }
                media.describe(items, remote)
            token = secrets.token_urlsafe(24)
            self._preview = (token, local, current, items, data)
            return dict(token=token, items=items, tracks=len(local), revision=current["revision"])

    def cache(self, sha, source=None):
        if not re.fullmatch("[a-f0-9]{64}", sha):
            raise ValueError("Invalid audio digest")
        path = self.root / "blobs" / sha
        if path.exists():
            if digest(path) != sha:
                raise ValueError("Damaged recovery copy. Verify the disk.")
            return path
        source = source or self._sources.get(sha)
        if source is not None and sys.platform == "darwin":
            # APFS clones share storage until either file changes. Never hard-link live audio.
            import ctypes

            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                clone = Path(tmp) / "audio"
                if ctypes.CDLL(None).clonefile(os.fsencode(source), os.fsencode(clone), 1) == 0:
                    if digest(clone) != sha:
                        raise ValueError("Audio verification failed. Scan again.")
                    os.link(clone, path)
                    return path
        with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
            if source is not None:
                if source.is_symlink():
                    raise ValueError("Unexpected symlink")
                with source.open("rb") as src:
                    shutil.copyfileobj(src, temp)
            else:
                with self.request("GET", "/blobs/" + sha, stream=True) as response:
                    for chunk in response.iter_content(1024 * 1024):
                        temp.write(chunk)
            temp.flush()
            os.fsync(temp.fileno())
            if digest(Path(temp.name)) != sha:
                raise ValueError("Audio verification failed. Scan again.")
            os.link(temp.name, path)
        return path

    def apply(self, token, decisions):
        with self.locked():
            if not getattr(self, "_preview", None) or token != self._preview[0]:
                raise ValueError("Review a fresh preview first")
            _, local, current, items, data = self._preview
            if (
                self.read() != data
                or self.inventory(data) != local
                or self.request("GET", "/state").json() != current
            ):
                raise ValueError("Library changed. Scan again.")
            if set(decisions) != {i["id"] for i in items}:
                raise ValueError("Review every change first")
            base = managed(data, (data["state"] or {}).get("tracks", {}))
            remote = managed(data, current["tracks"])
            tracks = resolve(base, local, remote, decisions, local_tags=data["tags"])
            tracks.update({uid: t for uid, t in current["tracks"].items() if uid not in remote})
            self._preview = None
            return self.start(data, current, local, tracks, f"Reviewed {len(items)} changes")

    def restore(self, revision, track=None):
        """Create a compensating revision on a clean, current client."""
        with self.locked():
            data = self.read()
            state = data["state"]
            if (
                not state
                or data["tags"]
                or data["pending"]
                or self.request("GET", "/state").json() != state
            ):
                raise ValueError("Sync before restoring")
            local = self.inventory(data)
            if local != {t["name"]: t["sha256"] for t in managed(data, state["tracks"]).values()}:
                raise ValueError("Review local changes before restoring")
            snapshot = self.request("GET", f"/state/{int(revision)}").json()
            if snapshot["hub"] != state["hub"]:
                raise ValueError("Wrong server")
            tracks = snapshot["tracks"]
            if track:
                if track not in tracks:
                    raise ValueError("Track absent at that revision")
                tracks = {**state["tracks"], track: tracks[track]}
            return self.start(data, state, local, tracks, f"Restored from revision {revision}")

    def start(self, data, current, local, tracks, summary):
        self.check_lineage(data["state"], current)
        _validate(tracks)
        visible = managed(data, tracks)
        previous = managed(data, current["tracks"])
        if not visible and (local or previous):
            raise ValueError("Refusing an empty library")
        if data.get("attached"):
            hidden = {k: t for k, t in tracks.items() if k not in visible}
            if hidden != {k: t for k, t in current["tracks"].items() if k not in previous}:
                raise ValueError("Review queue changes must be made on the hub")
        known = {t["sha256"] for t in current["tracks"].values()}
        for name, sha in local.items():
            self.cache(sha, self._path(name))
        for sha in {t["sha256"] for t in tracks.values()}:
            path = self.cache(sha)
            if sha not in known:
                with path.open("rb") as body:
                    self.request("PUT", "/blobs/" + sha, data=body)
        if self.inventory(data) != local:
            raise ValueError("Local changes during transfer. Scan again.")
        self._check_review(data, current)
        job = dict(before=local, server=current, tracks=tracks, summary=summary, run=str(uuid4()))
        self.save(pending=job)
        return self.finish(data, job)

    def resume(self):
        with self.locked():
            data = self.read()
            if not data["pending"]:
                raise ValueError("No pending sync")
            return self.finish(data, data["pending"])

    def finish(self, data, job):
        old = job["server"]
        tracks = job["tracks"]
        state = self.request("GET", "/state").json()
        if state["hub"] != old["hub"]:
            raise ValueError("Unexpected server")
        self.check_lineage(data["state"], state)
        expected = old["revision"] + int(old["tracks"] != tracks)
        if state == old and tracks != old["tracks"]:
            if self.inventory(data) != job["before"]:
                self.save(pending=None)
                raise ValueError("Local files changed before commit. Review again.")
            state = self.request(
                "POST", "/commit", json={**old, "tracks": tracks, "device": data["device"]}
            ).json()
        if state["revision"] > expected:
            state = self.request("GET", f"/state/{expected}").json()
        if state["revision"] != expected or state["tracks"] != tracks:
            if self.inventory(data) == job["before"]:
                self.save(pending=None)
            raise ValueError("Conflicting server update. Review again.")
        # Persist a portable, versioned recovery set even when a laptop skipped revisions.
        with tempfile.TemporaryDirectory(dir=self.root / "backups") as tmp:
            archive = Path(tmp) / "catalog.json.gz"
            with (
                self.request("GET", f"/backup?revision={expected}", stream=True) as response,
                archive.open("xb") as out,
            ):
                for chunk in response.iter_content(1024 * 1024):
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            required = set()
            prior = data["state"]
            for revision in backup_states(archive):
                if revision["hub"] != old["hub"]:
                    raise ValueError("Unexpected history")
                if (
                    prior
                    and revision["revision"] == prior["revision"]
                    and revision["tracks"] != prior["tracks"]
                ):
                    raise ValueError("Divergent history. Keep the existing backup.")
                required.update(t["sha256"] for t in revision["tracks"].values())
            if revision["revision"] != expected or revision["tracks"] != tracks:
                raise ValueError("Backup did not match commit")
            for sha in required:
                self.cache(sha)
            os.replace(archive, self.root / "backups" / "catalog.json.gz")
        self.install(data, job)
        now = datetime.now(UTC).isoformat()
        entry = dict(at=now, summary=job["summary"], revision=expected)
        self.save(
            state={k: state[k] for k in ("hub", "revision", "tracks")},
            tags={},
            pending=None,
            log=[entry, *data["log"]],
            last_backup=now,
        )
        return self.status()

    def install(self, data, job):
        """Archive before replacing. Resume only over recognized bytes, never overwrite."""
        visible = managed(data, job["tracks"])
        target = {t["name"]: t["sha256"] for t in visible.values()}
        if len(target) != len(visible):
            raise ValueError("Duplicate target")
        archive = self.root / "history" / job["run"]
        archive.mkdir(mode=0o700, exist_ok=True)
        if archive.is_symlink() or not archive.is_dir():
            raise ValueError("Invalid recovery directory")
        before = job["before"]
        # During recovery all originals may already be in the archive.
        after = {**data, "state": {"tracks": job["tracks"]}}
        actual = self.inventory(after, allow_empty=True)
        for name, sha in actual.items():
            if sha not in (before.get(name), target.get(name)):
                raise ValueError("Unexpected local edit. Preserved both copies.")
        fd = os.open(self.music, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if [info.st_dev, info.st_ino] != data["folder_id"]:
                raise ValueError("Music directory changed. Check workspace before continuing.")
            self._install_files(
                archive, actual, before, target, fd if data.get("attached") else None
            )
        finally:
            os.close(fd)
        if self.inventory(after, allow_empty=True) != target:
            raise ValueError("Local verification failed. Inspect recovery folder.")

    def _install_files(self, archive, actual, before, target, fd):
        for name, sha in before.items():
            if target.get(name) == sha:
                if actual.get(name) != sha:
                    raise ValueError("Unexpected missing file")
                continue
            path = self._path(name)
            saved = archive / name
            if actual.get(name) == sha and not saved.exists():
                if fd is None:
                    os.rename(path, saved)
                else:
                    os.rename(path.name, saved, src_dir_fd=fd)
            if not saved.exists() or digest(saved) != sha:
                raise ValueError("Original changed. Inspect recovery folder.")
        for name, sha in target.items():
            if actual.get(name) == sha:
                continue
            path = self._path(name)
            with tempfile.NamedTemporaryFile(dir=archive) as f:
                with self.cache(sha).open("rb") as src:
                    shutil.copyfileobj(src, f)
                f.flush()
                os.fsync(f.fileno())
                if fd is None:
                    os.link(f.name, path)
                else:
                    os.link(f.name, path.name, dst_dir_fd=fd)
