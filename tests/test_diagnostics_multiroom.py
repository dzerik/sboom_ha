"""Passive diagnostics from paired coordinators with independent speaker clocks."""

import json

import pytest
from salute_client.sboom._models import DeviceState, SpeakerState
from sboom_ha import diagnostics

from tests._fakes import build_coordinator, make_entry, make_track
from tests._ha_stubs import HomeAssistant


@pytest.fixture
def pair(monkeypatch):
    hass = HomeAssistant()
    monkeypatch.setattr(diagnostics, "monotonic", lambda: 100.0)
    members = []
    for own, peer, channel, role, position, received in (
        ("speaker-a", "speaker-b", "left", "MASTER", 72, 98.0),
        ("speaker-b", "speaker-a", "right", "SLAVE", 70, 99.0),
    ):
        device = DeviceState(
            multiroom_mode=role,
            stereo_pair_active=True,
            stereo_pair_channel=channel,
            stereo_pair_device=peer,
        )
        track = make_track(
            track_id="private-id", position_sec=position, position_ts_ms=position * 99999
        )
        track.media_source = "MUSIC"
        track.buffering = False
        track.playback_speed = 1.0
        track.received_monotonic = received
        coord = build_coordinator(
            hass=hass,
            entry=make_entry(device_id=own, entry_id=channel),
            state=SpeakerState(device=device),
            track=track,
        )
        coord.connected = True
        coord.stereo_updated_at = coord.playback_updated_at = received
        members.append(coord)
    return members


async def snapshot(coord):
    result = await diagnostics.async_get_config_entry_diagnostics(coord.hass, coord.entry)
    return result["multiroom"]


async def test_passive_offset_aligns_reports_on_ha_clock_without_identifiers(pair):
    first, second = [await snapshot(coord) for coord in pair]
    assert first["kind"] == second["kind"] == "stereo_pair"
    assert first["position_delta_sec"] == 3.0
    assert second["position_delta_sec"] == -3.0
    assert first["quantization_sec"] == 1
    assert first["network_delay_known"] is False
    assert first["reason"] is None
    assert "private-id" not in json.dumps(first) and "speaker-" not in json.dumps(first)


@pytest.mark.parametrize(
    ("mode", "kind", "reason"),
    [
        ("MULTIROOM", "temporary_group", "group_members_unknown"),
        ("MASTER", "unknown", "unconfirmed_membership"),
        ("SLAVE", "unknown", "unconfirmed_membership"),
        ("NONE", "none", "not_grouped"),
        ("private-mode", "unknown", "unconfirmed_membership"),
    ],
)
async def test_temporary_groups_never_infer_peers_from_a_shared_track(pair, mode, kind, reason):
    for coord in pair:
        coord.state.device = DeviceState(multiroom_mode=mode)
    result = await snapshot(pair[0])
    assert result["kind"] == kind and result["reason"] == reason
    assert result["position_delta_sec"] is None
    assert result["dissolve_latency_sec"] is None
    assert result["dissolve_reason"] == "no_transition_timestamps"
    assert "private-mode" not in repr(result)


@pytest.mark.parametrize(
    ("object_name", "key", "value", "reason"),
    [
        ("coord", "connected", False, "offline"),
        ("coord", "stereo_updated_at", 1.0, "stale_topology"),
        ("coord", "playback_updated_at", None, "stale_playback"),
        ("device", "stereo_pair_active", False, "inactive_pair"),
        ("device", "multiroom_mode", "MASTER", "incompatible_roles"),
        ("track", "track_id", "other", "different_recording"),
        ("track", "provider", "other", "different_recording"),
        ("track", "duration_sec", 150, "different_recording"),
        ("track", "media_source", "RADIO", "different_recording"),
        ("track", "playing", False, "not_playing"),
        ("track", "playing_known", False, "not_playing"),
        ("track", "buffering", True, "not_playing"),
        ("track", "playback_speed", None, "incompatible_speed"),
        ("track", "playback_speed", 2.0, "incompatible_speed"),
        ("track", "position_sec", None, "invalid_position"),
        ("track", "position_sec", 240, "invalid_position"),
        ("track", "received_monotonic", 101.0, "stale_position"),
        ("track", "received_monotonic", 2.0, "stale_position"),
    ],
)
async def test_unreliable_reports_explain_missing_offset(pair, object_name, key, value, reason):
    own, peer = pair
    setattr(
        {"coord": peer, "device": peer.device_state, "track": peer.track}[object_name], key, value
    )
    result = await snapshot(own)
    assert result["position_delta_sec"] is None
    assert result["reason"] == reason


async def test_invalid_retained_mode_and_private_values_are_not_exported(pair):
    for coord in pair:
        coord.state.device = DeviceState(
            multiroom_mode="MULTIROOM",
            stereo_fields_present=frozenset({"invalid_multiroom_mode"}),
        )
    result = await snapshot(pair[0])
    assert result["kind"] == "unknown"
    pair[0].state.device.multiroom_mode = "private-mode"
    report = await diagnostics.async_get_config_entry_diagnostics(pair[0].hass, pair[0].entry)
    assert "private-mode" not in json.dumps(report)
