"""Tests for libsync.soulseek.cache."""

from __future__ import annotations

from factories import make_candidate

from libsync.soulseek.cache import SoulseekSearchCache


def _cache(tmp_path) -> SoulseekSearchCache:
    return SoulseekSearchCache(str(tmp_path / "soulseek_cache.db"))


def test_get_miss_returns_none(tmp_path):
    assert _cache(tmp_path).get("nothing here") is None


def test_set_then_get_roundtrips_and_preserves_order(tmp_path):
    cache = _cache(tmp_path)
    cands = [
        make_candidate(username="a", score=0.9),
        make_candidate(username="b", score=0.5),
    ]
    cache.set("daft punk around the world", cands)
    out = cache.get("daft punk around the world")
    assert out == cands
    assert [c.username for c in out] == ["a", "b"]


def test_query_key_is_normalized(tmp_path):
    cache = _cache(tmp_path)
    cache.set("Daft Punk - Around the World!", [make_candidate()])
    # Different punctuation/casing/whitespace must hit the same entry.
    assert cache.get("daft   punk  around the world") is not None


def test_set_overwrites_existing_entry(tmp_path):
    cache = _cache(tmp_path)
    cache.set("q", [make_candidate(username="old")])
    cache.set("q", [make_candidate(username="new")])
    out = cache.get("q")
    assert len(out) == 1
    assert out[0].username == "new"


def test_clear_empties_cache(tmp_path):
    cache = _cache(tmp_path)
    cache.set("q1", [make_candidate()])
    cache.set("q2", [make_candidate()])
    assert cache.clear() == 2
    assert cache.get("q1") is None


def test_persists_across_instances(tmp_path):
    path = str(tmp_path / "c.db")
    SoulseekSearchCache(path).set("q", [make_candidate(username="persisted")])
    out = SoulseekSearchCache(path).get("q")
    assert out is not None and out[0].username == "persisted"


def test_corrupt_entry_returns_none(tmp_path):
    cache = _cache(tmp_path)
    cache.set("q", [make_candidate()])
    # Corrupt the stored JSON directly.
    with cache._get_connection() as conn:
        conn.execute(
            "UPDATE search_results SET results_json = ? WHERE query_key = ?", ("{bad", "q")
        )
    assert cache.get("q") is None
