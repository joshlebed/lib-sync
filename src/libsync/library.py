"""Offline, read-only inventories and three-way comparison of a flat music folder."""

import argparse
import hashlib
import json
import os
import stat
import unicodedata
from collections import defaultdict
from pathlib import Path

AUDIO = {".mp3", ".flac", ".m4a", ".aac", ".wav", ".aif", ".aiff", ".alac", ".ogg", ".opus"}
Inventory = dict[str, str]


def _entries(root: Path) -> dict[str, tuple[int, ...]]:
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Expected a real library directory")
    found = {}
    names = set()
    for path in root.iterdir():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Review nested directory, symlink or special file: {path.name}")
        if path.suffix.lower() not in AUDIO:
            continue
        key = unicodedata.normalize("NFC", path.name.casefold())
        if key in names:
            raise ValueError(f"Ambiguous filename: {path.name}")
        names.add(key)
        found[path.name] = (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )
    if not found:
        raise ValueError("No audio found. Check the folder before planning changes.")
    return found


def scan(root: Path) -> Inventory:
    """Do not publish a partial inventory if the folder changes during the scan."""
    before = _entries(root)
    inventory = {}
    for name in sorted(before):
        fd = os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino) != before[name][:2] or not stat.S_ISREG(info.st_mode):
                raise ValueError("Library changed during scan")
            inventory[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    if before != _entries(root):
        raise ValueError("Library changed during scan")
    return inventory


def changes(base: Inventory, local: Inventory, server: Inventory) -> dict[str, list[str]]:
    """Compare bytes by name. Never assume that equal audio identifies a recording."""
    unique = set()
    for name in base.keys() | local.keys() | server.keys():
        folded = unicodedata.normalize("NFC", name.casefold())
        if folded in unique:
            raise ValueError(f"Ambiguous cross-device filename: {name}")
        unique.add(folded)
    result = defaultdict(list)
    for name in sorted(base.keys() | local.keys() | server.keys()):
        old, left, right = base.get(name), local.get(name), server.get(name)
        if left == right:
            continue
        if old != left and old != right:
            result["conflict"].append(name)
        elif old is None:
            result["local_add" if left else "server_add"].append(name)
        elif left is None or right is None:
            result["review_local_missing" if left is None else "review_server_missing"].append(name)
        else:
            result["review_local_edit" if left != old else "review_server_edit"].append(name)

    # Identify potential moves, while retaining both paths for explicit review.
    for side, current in (("local", local), ("server", server)):
        removed = defaultdict(list)
        added = defaultdict(list)
        for name in base.keys() - current.keys():
            removed[base[name]].append(name)
        for name in current.keys() - base.keys():
            added[current[name]].append(name)
        for digest in sorted(removed.keys() & added.keys()):
            if len(removed[digest]) == len(added[digest]) == 1:
                source, target = removed[digest][0], added[digest][0]
                if source in result.get(f"review_{side}_missing", []) and target in result.get(
                    f"{side}_add", []
                ):
                    result[f"possible_{side}_rename"].append(f"{source} -> {target}")
    return dict(result)


def load(path: Path) -> Inventory:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("Expected a version 1 inventory")
    files = data.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError("Missing or empty inventory")
    for name, digest in files.items():
        if (
            Path(name).name != name
            or Path(name).suffix.lower() not in AUDIO
            or not isinstance(digest, str)
            or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)
        ):
            raise ValueError("Invalid inventory entry")
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="action")
    commands.add_parser("scan").add_argument("folder", type=Path)
    preview = commands.add_parser("preview")
    for label in ("base", "local", "server"):
        preview.add_argument(label, type=Path)
    args = parser.parse_args()
    try:
        if args.action == "scan":
            output = {"version": 1, "files": scan(args.folder)}
        else:
            output = changes(load(args.base), load(args.local), load(args.server))
        print(json.dumps(output, indent=2, sort_keys=True))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
