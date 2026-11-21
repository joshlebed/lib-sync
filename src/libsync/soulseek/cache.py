"""SQLite-backed cache of Soulseek search results, keyed by normalized query.

Mirrors the structure of ``libsync.id.shazam.cache``. Caching matters here
because the Soulseek server rate-limits searches aggressively (a ban for ~30 min
on excess), so re-runs and retries must avoid re-searching.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

from libsync.soulseek.models import Candidate, normalize_query

logger = logging.getLogger("libsync")


class SoulseekSearchCache:
    """Per-query cache of ranked candidates."""

    def __init__(self, cache_path: str):
        self.cache_path = cache_path
        self._init_db()

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS search_results (
                    query_key TEXT PRIMARY KEY,
                    query TEXT NOT NULL,
                    results_json TEXT NOT NULL,
                    result_count INTEGER NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

    @contextmanager
    def _get_connection(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(self.cache_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def get(self, query: str) -> list[Candidate] | None:
        """Return cached candidates for a query, or None on a miss."""
        key = normalize_query(query)
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT results_json FROM search_results WHERE query_key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row["results_json"])
            return [Candidate.from_dict(item) for item in payload]
        except (json.JSONDecodeError, TypeError, KeyError) as exc:
            logger.warning(f"Discarding corrupt Soulseek cache entry for '{query}': {exc}")
            return None

    def set(self, query: str, candidates: list[Candidate]) -> None:
        """Store ranked candidates for a query (overwrites any existing entry)."""
        key = normalize_query(query)
        results_json = json.dumps([c.to_dict() for c in candidates])
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO search_results
                (query_key, query, results_json, result_count)
                VALUES (?, ?, ?, ?)
                """,
                (key, query, results_json, len(candidates)),
            )

    def clear(self) -> int:
        """Delete all cached searches; returns the number of rows removed."""
        with self._get_connection() as conn:
            deleted = conn.execute("DELETE FROM search_results").rowcount
        logger.info(f"Cleared {deleted} cached Soulseek searches")
        return deleted
