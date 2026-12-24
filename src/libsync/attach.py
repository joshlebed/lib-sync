"""Attach a verified, existing MP3 library without changing it or publishing a revision."""

import argparse
import json
import os
import tempfile
import unicodedata
from pathlib import Path

import requests

from libsync.client import Client, initialize, managed
from libsync.hub import _validate
from libsync.library import scan


def attach(root: Path, music: Path, device: str, port: int, token: str):
    if not token:
        raise ValueError("Set LIBSYNC_TOKEN or LIBSYNC_HUB_TOKEN")
    if music.is_symlink() or not music.is_dir():
        raise ValueError("Expected a real music directory")
    music = music.resolve(strict=True)
    if root.is_symlink() or root.exists():
        raise ValueError("Choose a new workspace")
    root = root.parent.resolve(strict=True) / root.name
    if root.is_relative_to(music) or root.parent.samefile(music):
        raise ValueError("Keep the workspace outside the music folder")
    info = music.stat()
    if root.parent.stat().st_dev != info.st_dev:
        raise ValueError("Choose a workspace on the same filesystem as the music")
    # A failed connection or mismatch must not leave a usable, empty baseline.
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        scratch = Path(tmp) / "probe"
        initialize(scratch, device, port)
        state = Client(scratch, token).request("GET", "/state/1").json()
    if state["revision"] != 1:
        raise ValueError("Expected the initial catalog revision")
    tracks = state["tracks"]
    _validate(tracks)
    if any(unicodedata.normalize("NFC", t["name"]) != t["name"] for t in tracks.values()):
        raise ValueError("Expected canonical NFC catalog filenames")
    active = managed({"attached": True}, tracks)
    if not active:
        raise ValueError("Empty initial library")
    baseline = {t["name"]: t["sha256"] for t in active.values()}
    known = {t["name"]: t["sha256"] for t in tracks.values()}
    local = {
        unicodedata.normalize("NFC", n): sha
        for n, sha in scan(music).items()
        if n.lower().endswith(".mp3")
    }
    missing = baseline.keys() - local.keys()
    extra = local.keys() - known.keys()
    changed = {n for n in local.keys() & known.keys() if local[n] != known[n]}
    if missing or extra or changed:
        raise ValueError(
            f"Initial MP3 mismatch: {len(missing)} missing, {len(extra)} unknown, "
            f"{len(changed)} changed. Inspect the files before attaching."
        )
    if not os.path.samestat(info, music.stat()) or music.resolve() != music:
        raise ValueError("Music folder changed during attachment")
    initialize(root, device, port, attached=music, state=state)
    return Client(root, token).status()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("music", type=Path)
    parser.add_argument("device")
    parser.add_argument("port", type=int)
    args = parser.parse_args(argv)
    token = os.environ.get("LIBSYNC_TOKEN") or os.environ.get("LIBSYNC_HUB_TOKEN")
    try:
        status = attach(args.workspace, args.music, args.device, args.port, token)
    except (OSError, ValueError, requests.RequestException) as exc:
        parser.error(str(exc))
    print(json.dumps(status, indent=2))


if __name__ == "__main__":
    main()
