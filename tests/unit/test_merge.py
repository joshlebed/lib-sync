from copy import deepcopy
from uuid import UUID

import pytest

from libsync.merge import plan, resolve

A = "a" * 64
B = "b" * 64
C = "c" * 64
ONE = "f6b1d30b-a595-46a7-ad0d-3a40a6e09649"
TWO = "771535a3-0ff3-4c46-83e0-14595b077daf"


def track(name="a.mp3", digest=A, **tags):
    return {"name": name, "sha256": digest, "tags": tags}


def explicit(items, side):
    return {item["id"]: side for item in items if not item["default"]}


def test_bootstrap_and_converge_without_side_effects():
    laptop = {"a.mp3": A}
    assert plan({}, laptop, {})[0]["default"] == "local"
    merged = resolve({}, laptop, {}, {})
    (uid,) = merged
    assert UUID(uid).version == 4
    assert merged == {uid: track()}
    assert plan({}, {}, merged)[0]["default"] == "server"
    assert resolve({}, {}, merged, {}) == merged
    assert plan({}, laptop, merged) == []
    assert plan(merged, laptop, merged) == []
    restored = resolve(merged, laptop, merged, {})
    restored[uid]["tags"]["genre"] = "new"
    assert merged == {uid: track()}


def test_simultaneous_additions():
    server = {TWO: track("b.flac", B)}
    laptop = {"a.mp3": A}
    merged = resolve({}, laptop, server, {})
    assert merged[TWO] == server[TWO]
    assert len(merged) == 2
    assert track() in merged.values()


@pytest.mark.parametrize("old", [{}, {ONE: track()}])
def test_same_name_different_bytes_requires_confirmation(old):
    server = {ONE: track(digest=B, genre="Dance")}
    laptop = {"a.mp3": C}
    items = plan(old, laptop, server)
    assert [i["kind"] for i in items if not i["default"]] == ["conflict"]
    with pytest.raises(ValueError, match="Review required"):
        resolve(old, laptop, server, {})
    assert resolve(old, laptop, server, explicit(items, "server")) == server
    assert resolve(old, laptop, server, explicit(items, "local")) == {
        ONE: track(digest=C, genre="Dance")
    }


def test_rename_and_independent_tags():
    base = {ONE: track(artist="A", genre="House")}
    laptop = {"new.mp3": A}
    server = {ONE: track(artist="A", genre="Techno")}
    edits = {ONE: {"artist": None, "mood": "Dark"}}
    original = deepcopy((base, laptop, server, edits))
    items = plan(base, laptop, server, local_tags=edits)
    assert len({i["id"] for i in items}) == 4
    assert [i["kind"] for i in items if not i["default"]] == ["rename"]
    assert resolve(base, laptop, server, explicit(items, "local"), local_tags=edits) == {
        ONE: track("new.mp3", genre="Techno", mood="Dark")
    }
    assert original == (base, laptop, server, edits)


def test_concurrent_renames_and_conflicting_tag():
    base = {ONE: track(genre="a")}
    laptop = {"local.mp3": A}
    server = {ONE: track("remote.mp3", genre="b")}
    edits = {ONE: {"genre": "c"}}
    items = plan(base, laptop, server, local_tags=edits)
    assert [i["kind"] for i in items] == ["conflict", "conflict"]
    decisions = {i["id"]: "local" if "Laptop name" in i["detail"] else "server" for i in items}
    assert resolve(base, laptop, server, decisions, local_tags=edits) == {
        ONE: track("local.mp3", genre="b")
    }
    assert plan(base, {"remote.mp3": A}, server, local_tags={ONE: {"genre": "b"}}) == []


@pytest.mark.parametrize("local_changed", [True, False])
def test_replacements(local_changed):
    base = {ONE: track(genre="dance")}
    laptop = {"a.mp3": B if local_changed else A}
    server = {ONE: track(digest=A if local_changed else B, genre="dance")}
    items = plan(base, laptop, server)
    assert [item["kind"] for item in items] == ["replace"]
    with pytest.raises(ValueError):
        resolve(base, laptop, server, {})
    for side in ["local", "server"]:
        merged = resolve(base, laptop, server, explicit(items, side))
        assert merged[ONE]["sha256"] == (
            laptop["a.mp3"] if side == "local" else server[ONE]["sha256"]
        )
        assert merged[ONE]["tags"] == {"genre": "dance"}


@pytest.mark.parametrize("missing", ["local", "server"])
@pytest.mark.parametrize("edited", [False, True])
def test_delete_or_restore(missing, edited):
    base = {ONE: track(), TWO: track("b.wav", B)}
    laptop = {"b.wav": B}
    server = {TWO: base[TWO]}
    digest = C if edited else A
    if missing == "local":
        server[ONE] = track(digest=digest)
    else:
        laptop["a.mp3"] = digest
    items = plan(base, laptop, server)
    assert [i["kind"] for i in items] == ["conflict" if edited else "delete"]
    with pytest.raises(ValueError):
        resolve(base, laptop, server, {})
    assert resolve(base, laptop, server, explicit(items, missing)) == {TWO: base[TWO]}
    keep = "server" if missing == "local" else "local"
    assert resolve(base, laptop, server, explicit(items, keep))[ONE] == track(digest=digest)


def test_safety():
    base = {ONE: track()}
    with pytest.raises(ValueError, match="Empty"):
        plan(base, {}, base)
    with pytest.raises(ValueError, match="Ambiguous rename"):
        plan(base, {"b.mp3": A, "c.mp3": A}, base)
    with pytest.raises(ValueError, match="Ambiguous case"):
        plan({}, {"É.mp3": B}, {ONE: track("é.mp3")})
    with pytest.raises(ValueError, match="collides"):
        plan(base, {"b.mp3": A}, {ONE: track(), TWO: track("b.mp3", B)})
    with pytest.raises(ValueError, match="Unsafe"):
        plan({}, {}, {ONE: track("../escape.mp3")})
    with pytest.raises(ValueError, match="Unknown decision"):
        resolve(base, {"a.mp3": A}, base, {"stale": "local"})
    with pytest.raises(ValueError, match="Review required"):
        resolve(base, {"b.mp3": A}, base, explicit(plan(base, {"b.mp3": A}, base), "invalid"))


def test_renamed_server_and_updated_local_file():
    base = {ONE: track()}
    local = {"a.mp3": B}
    server = {ONE: track("new.mp3")}
    items = plan(base, local, server)
    decisions = {i["id"]: "server" if i["kind"] == "rename" else "local" for i in items}
    assert resolve(base, local, server, decisions) == {ONE: track("new.mp3", B)}


@pytest.mark.parametrize("bad", ["a\n.mp3", "a\\b.mp3", "a" * 252 + ".mp3"])
def test_filename_rejected_before_transfer(bad):
    with pytest.raises(ValueError):
        plan({}, {bad: A}, {})


def test_local_patch_for_missing_track_does_not_get_dropped():
    base = {ONE: track(), TWO: track("b.mp3", B)}
    with pytest.raises(ValueError, match="edited track"):
        plan(base, {"b.mp3": B}, base, local_tags={ONE: {"genre": "new"}})
