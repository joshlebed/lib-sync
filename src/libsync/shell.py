"""One self-contained, data-free library UI release for the hub and offline Macs."""

import hashlib
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def bundle():
    root = Path(__file__).parent
    page = (root / "catalog.html").read_text()
    for name in ("tree", "filters", "table", "studio", "spotify"):
        for suffix, tag, marker in (
            ("js", "script", f'<script src="/{name}.js"></script>'),
            ("css", "style", f'<link rel="stylesheet" href="/{name}.css">'),
        ):
            asset = (root / f"{name}.{suffix}").read_text()
            if page.count(marker) != 1 or f"</{tag}>" in asset:
                raise ValueError("Invalid UI release")
            page = page.replace(marker, f"<{tag}>{asset}</{tag}>")
    body = page.encode()
    return body, hashlib.sha256(body).hexdigest()
