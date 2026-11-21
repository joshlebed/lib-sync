"""Data models for the Soulseek module.

Pure-Python and aioslsk-free: ``Candidate.from_search_result`` accepts
duck-typed ``SearchResult``/``FileData`` objects (anything exposing the right
attributes), so these models can be built from real aioslsk objects in
production and from plain fakes in tests without importing aioslsk.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

# Soulseek file attribute keys (protocol constants, stable; mirrors aioslsk's
# AttributeKey enum so we don't have to import aioslsk to decode metadata).
ATTR_BITRATE = 0
ATTR_DURATION = 1
ATTR_VBR = 2
ATTR_SAMPLE_RATE = 4
ATTR_BIT_DEPTH = 5

LOSSLESS_EXTENSIONS = frozenset({"flac", "wav", "aiff", "aif", "alac", "ape"})

_PUNCT_TO_SPACE = re.compile(r"[^\w\s]+", flags=re.UNICODE)
_WHITESPACE = re.compile(r"\s+")


def normalize_query(text: str) -> str:
    """Lowercase, drop punctuation, and collapse whitespace for a search query.

    Soulseek search is fuzzy token matching, so punctuation mostly hurts. This is
    also used as the cache key, so it must be deterministic.
    """
    text = _PUNCT_TO_SPACE.sub(" ", text.lower())
    return _WHITESPACE.sub(" ", text).strip()


def basename(remote_path: str) -> str:
    """Last path component of a Soulseek remote path (paths use backslashes)."""
    return remote_path.replace("\\", "/").rsplit("/", 1)[-1]


def extension_of(remote_path: str) -> str:
    """Lowercased file extension without the dot, or '' if none."""
    name = basename(remote_path)
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _attribute_map(attributes: Any) -> dict[int, int]:
    """Flatten aioslsk file attributes into ``{key: value}``.

    Tolerates both attribute objects (``.key``/``.value``) and ``(key, value)``
    pairs, since the exact aioslsk representation is beta and may vary.
    """
    out: dict[int, int] = {}
    for attr in attributes or []:
        if hasattr(attr, "key"):
            out[int(attr.key)] = int(attr.value)
        else:
            key, value = attr
            out[int(key)] = int(value)
    return out


@dataclass(frozen=True)
class WantedTrack:
    """A song we want to acquire, normalized from some input source."""

    artist: str
    title: str
    source: str = ""  # adapter label, e.g. "list:wishlist.txt"

    @property
    def display(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title

    @property
    def query(self) -> str:
        """The string sent to Soulseek search."""
        return normalize_query(f"{self.artist} {self.title}" if self.artist else self.title)

    @property
    def key(self) -> str:
        """Stable dedupe/identity key."""
        return f"{self.artist.strip().lower()}|{self.title.strip().lower()}"

    @property
    def target_stem(self) -> str:
        """Filesystem-safe base name (no extension) for this track's download."""
        stem = self.display if self.artist else self.title
        return re.sub(r'[/\\:*?"<>|]+', "_", stem).strip()

    def target_filename(self, ext: str) -> str:
        """Deterministic local filename for a chosen download of this track."""
        ext = ext.lstrip(".")
        return f"{self.target_stem}.{ext}" if ext else self.target_stem

    @classmethod
    def from_line(cls, line: str, source: str = "") -> WantedTrack | None:
        """Parse one ``Artist - Title`` (or bare ``Title``) line; None if blank."""
        line = line.strip()
        if not line or line.startswith("#"):
            return None
        if " - " in line:
            artist, title = line.split(" - ", 1)
            return cls(artist=artist.strip(), title=title.strip(), source=source)
        return cls(artist="", title=line, source=source)


@dataclass(frozen=True)
class Candidate:
    """One downloadable file offered by one peer, with quality/availability info."""

    username: str
    filename: str  # full remote path
    filesize: int
    extension: str
    bitrate: int | None = None  # kbps
    duration_s: int | None = None
    sample_rate: int | None = None  # Hz
    has_free_slots: bool = False
    queue_length: int = 0
    avg_speed: int = 0  # bytes/sec
    locked: bool = False
    score: float = 0.0  # match quality vs the WantedTrack, set by ranking

    @property
    def basename(self) -> str:
        return basename(self.filename)

    @property
    def is_lossless(self) -> bool:
        return self.extension in LOSSLESS_EXTENSIONS

    @property
    def size_mb(self) -> float:
        return self.filesize / 1_000_000

    @classmethod
    def from_search_result(cls, result: Any, file: Any, *, locked: bool = False) -> Candidate:
        """Build a Candidate from a (duck-typed) aioslsk SearchResult + FileData.

        ``result`` must expose ``username``/``has_free_slots``/``avg_speed``/
        ``queue_size``; ``file`` must expose ``filename``/``filesize`` and,
        optionally, ``extension``/``attributes``.
        """
        attrs = _attribute_map(getattr(file, "attributes", None))
        ext = (getattr(file, "extension", "") or extension_of(file.filename)).lower().lstrip(".")
        return cls(
            username=result.username,
            filename=file.filename,
            filesize=int(getattr(file, "filesize", 0) or 0),
            extension=ext,
            bitrate=attrs.get(ATTR_BITRATE),
            duration_s=attrs.get(ATTR_DURATION),
            sample_rate=attrs.get(ATTR_SAMPLE_RATE),
            has_free_slots=bool(getattr(result, "has_free_slots", False)),
            queue_length=int(getattr(result, "queue_size", 0) or 0),
            avg_speed=int(getattr(result, "avg_speed", 0) or 0),
            locked=locked,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Candidate:
        return cls(**data)


@dataclass
class DownloadProgress:
    """A snapshot of an in-flight (or finished) download, UI-agnostic."""

    status: str  # "queued" | "downloading" | "done" | "failed" | "cancelled"
    bytes_transferred: int = 0
    filesize: int | None = None
    speed: float = 0.0  # bytes/sec
    fail_reason: str | None = None

    @property
    def pct(self) -> float:
        if not self.filesize:
            return 0.0
        return min(1.0, self.bytes_transferred / self.filesize)


@dataclass
class EngineEvent:
    """An out-of-band engine signal forwarded to a UI/headless presenter."""

    kind: str  # "kicked" | "disconnected" | "login_failed" | "session_started"
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)
