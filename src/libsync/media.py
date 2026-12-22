"""Read-only media for the desk. Browser IDs never contain filesystem paths."""

import base64
import io
import os
import re
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path

import mutagen
from mutagen.flac import Picture
from PIL import Image

TYPES = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".alac": "audio/mp4",
    ".aac": "audio/aac",
    ".aiff": "audio/aiff",
    ".aif": "audio/aiff",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
}


def thumbnail(audio, tags):
    pictures = getattr(audio, "pictures", [])
    if hasattr(tags, "getall"):
        pictures = tags.getall("APIC")
    if pictures:
        raw = next((p for p in pictures if p.type == 3), pictures[0]).data
    elif tags.get("covr"):
        raw = tags["covr"][0]
    elif tags.get("metadata_block_picture"):
        raw = Picture(base64.b64decode(tags["metadata_block_picture"][0])).data
    else:
        return None
    if len(raw) > 16 * 1024**2:
        return None
    with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as image:
        if image.width * image.height > 25_000_000:
            return None
        image.thumbnail((192, 192))
        output = io.BytesIO()
        image.convert("RGB").save(output, "JPEG", quality=82)
        return "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode()


def metadata(stream, *, lazy=False):
    info = {}
    try:
        audio = mutagen.File(stream)
        tags = getattr(audio, "tags", None) or {}
        for key, names in (
            ("title", ("TIT2", "©nam", "title")),
            ("artist", ("TPE1", "©ART", "artist")),
            ("album", ("TALB", "©alb", "album")),
        ):
            for name in names:
                value = tags.get(name)
                if value:
                    info[key] = str(value[0] if isinstance(value, list) else value).strip()[:512]
                    break
        if lazy:
            info["cover"] = bool(
                getattr(audio, "pictures", [])
                or tags.get("covr")
                or tags.get("metadata_block_picture")
                or (hasattr(tags, "getall") and tags.getall("APIC"))
            )
        else:
            info["cover"] = thumbnail(audio, tags)
    except (
        OSError,
        ValueError,
        TypeError,
        IndexError,
        KeyError,
        mutagen.MutagenError,
        Image.DecompressionBombError,
    ):
        # Bad optional tags or artwork must not prevent a sync.
        pass
    return info


def byte_range(header, size):
    """Return a half-open interval, or None for an unsatisfiable request."""
    if header is None:
        return 0, size
    match = re.fullmatch(r"bytes=(\d{0,19})-(\d{0,19})", header)
    if not match or not any(match.groups()):
        return None
    if not match[1]:
        start, end = max(0, size - int(match[2])), size
    else:
        start = int(match[1])
        end = min(size, int(match[2]) + 1) if match[2] else size
    return (start, end) if start < end else None


def chunks(stream, count):
    while count:
        chunk = stream.read(min(count, 131072))
        if not chunk:
            return
        yield chunk
        count -= len(chunk)


class Media:
    def __init__(self, client):
        self.client = client
        self.folder = client.read()["folder_id"]
        self.library = {}
        self.review = {}

    @contextmanager
    def local(self, name):
        if Path(name).name != name or Path(name).suffix.lower() not in TYPES:
            raise ValueError("Invalid track")
        directory = os.open(self.client.music, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(directory)
            if [info.st_dev, info.st_ino] != self.folder:
                raise ValueError("Library folder changed")
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        finally:
            os.close(directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Invalid track")
            yield stream, (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

    def describe(self, items, remote=None):
        sources = {}
        indexed = {}
        for item in items:
            name = item["name"]
            if name not in indexed:
                sha = (remote or {}).get(name)
                if sha:
                    info = self.client.request("GET", "/media/" + sha).json()
                    stamp = None
                else:
                    with self.local(name) as (stream, stamp):
                        info = metadata(stream, lazy=remote is None)
                key = secrets.token_hex(16)
                sources[key] = name, sha, stamp
                indexed[name] = dict(info, audio=key, source="Server" if sha else "Laptop")
            item.update(indexed[name])
        if remote is None:
            self.library = sources
        else:
            self.review = sources
        return items

    def browse(self):
        names = sorted(
            (
                p.name
                for p in self.client.music.iterdir()
                if p.suffix.lower() in TYPES and not p.is_symlink() and p.is_file()
            ),
            key=str.casefold,
        )
        return self.describe([{"name": name} for name in names])

    def cover(self, key):
        source = self.library.get(key)
        if not source:
            return None
        name, _, stamp = source
        with self.local(name) as (stream, current):
            if current != stamp:
                return None
            data = metadata(stream).get("cover")
            return base64.b64decode(data.split(",", 1)[1]) if data else None

    def play(self, handler, key):
        source = self.library.get(key) or self.review.get(key)
        if not source:
            return handler.respond(404, {"error": "Refresh the track list"})
        name, sha, stamp = source
        mime = TYPES[Path(name).suffix.lower()]
        header = handler.headers.get("Range")
        if sha:
            headers = {} if header is None else {"Range": header}
            with self.client.request(
                "GET", "/blobs/" + sha, headers=headers, stream=True, allow_range_error=True
            ) as response:
                handler.audio(
                    response.status_code,
                    mime,
                    int(response.headers["Content-Length"]),
                    response.headers.get("Content-Range"),
                    response.raw,
                )
        else:
            with self.local(name) as (stream, current):
                if stamp != current:
                    raise ValueError("Track changed. Refresh the track list.")
                size = stamp[2]
                interval = byte_range(header, size)
                if not interval:
                    return handler.audio(416, mime, 0, f"bytes */{size}", stream)
                start, end = interval
                stream.seek(start)
                handler.audio(
                    206 if header else 200,
                    mime,
                    end - start,
                    f"bytes {start}-{end - 1}/{size}" if header else None,
                    stream,
                )
