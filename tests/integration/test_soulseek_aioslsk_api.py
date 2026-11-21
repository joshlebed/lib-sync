"""Guardrail tests against the real aioslsk API.

These confirm our models/engine still line up with the (beta, pinned) aioslsk
library. They're skipped automatically when the optional ``soulseek`` extra
isn't installed, so the base test suite stays dependency-light.
"""

from __future__ import annotations

import pytest

pytest.importorskip("aioslsk")


def test_candidate_builds_from_real_aioslsk_objects():
    from aioslsk.protocol.primitives import Attribute, FileData
    from aioslsk.search.model import SearchResult

    from libsync.soulseek.models import Candidate

    file = FileData(
        unknown=1,
        filename=r"music\Daft Punk - Around the World.flac",
        filesize=38_000_000,
        extension="flac",
        attributes=[Attribute(0, 1411), Attribute(1, 428), Attribute(4, 44100)],
    )
    result = SearchResult(
        ticket=1,
        username="dj_mike",
        has_free_slots=True,
        avg_speed=2_000_000,
        queue_size=0,
        shared_items=[file],
        locked_results=[],
    )
    cand = Candidate.from_search_result(result, file)
    assert cand.username == "dj_mike"
    assert cand.bitrate == 1411
    assert cand.duration_s == 428
    assert cand.sample_rate == 44100
    assert cand.is_lossless is True


def test_attribute_key_constants_match_aioslsk():
    from aioslsk.protocol.primitives import AttributeKey

    from libsync.soulseek import models

    assert models.ATTR_BITRATE == AttributeKey.BITRATE.value
    assert models.ATTR_DURATION == AttributeKey.DURATION.value
    assert models.ATTR_SAMPLE_RATE == AttributeKey.SAMPLE_RATE.value
    assert models.ATTR_BIT_DEPTH == AttributeKey.BIT_DEPTH.value


def test_engine_state_map_covers_all_transfer_states():
    from aioslsk.transfer.state import TransferState

    from libsync.soulseek.engine import _STATE_TO_STATUS

    for state in TransferState.State:
        assert state.name in _STATE_TO_STATUS, f"unmapped transfer state {state.name}"


def test_settings_paths_used_by_config_exist():
    """config.build_settings sets network.listening.port and shares.download."""
    from aioslsk.settings import CredentialsSettings, Settings

    settings = Settings(credentials=CredentialsSettings(username="u", password="p"))
    assert hasattr(settings.network.listening, "port")
    assert hasattr(settings.shares, "download")
