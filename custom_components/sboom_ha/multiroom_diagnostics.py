"""Read-only comparison of reported positions, never of speaker clock timestamps."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .stereo import _freshness_limit

if TYPE_CHECKING:
    from .coordinator import SboomCoordinator
    from .stereo import StereoPairInfo


def _unavailable(own: SboomCoordinator, peer: SboomCoordinator, now: float) -> str | None:
    """Reject stale, contradictory and unrelated observations before extrapolating."""
    for member in (own, peer):
        if not member.connected or member.stopping:
            return "offline"
        limit = _freshness_limit(member)
        if member.stereo_updated_at is None or not 0 <= now - member.stereo_updated_at <= limit:
            return "stale_topology"
        device = member.device_state
        if not device or device.stereo_pair_active is not True:
            return "inactive_pair"
        if "invalid_multiroom_mode" in (device.stereo_fields_present or ()):
            return "incompatible_roles"
        track = member.track
        if (
            not track
            or not track.playing_known
            or not track.playing
            or track.buffering is not False
        ):
            return "not_playing"
        if member.playback_updated_at is None or not 0 <= now - member.playback_updated_at <= limit:
            return "stale_playback"
        received = track.received_monotonic
        if received is None or not 0 <= now - received <= limit:
            return "stale_position"
        if not track.track_id or not track.provider or track.media_source != "MUSIC":
            return "different_recording"
        if type(track.duration_sec) is not int or type(track.position_sec) is not int:
            return "invalid_position"
        if not 0 <= track.position_sec < track.duration_sec:
            return "invalid_position"
        speed = track.playback_speed
        if type(speed) not in (int, float) or not 0.5 <= speed <= 2:
            return "incompatible_speed"
        if track.position_sec + (now - received) * speed >= track.duration_sec:
            return "past_end"
    if {own.device_state.multiroom_mode, peer.device_state.multiroom_mode} != {"MASTER", "SLAVE"}:
        return "incompatible_roles"
    first, second = own.track, peer.track
    if (
        first.track_id != second.track_id
        or first.provider != second.provider
        or first.duration_sec != second.duration_sec
        or first.release_id != second.release_id
    ):
        return "different_recording"
    if first.playback_speed != second.playback_speed:
        return "incompatible_speed"
    return None


def multiroom_diagnostics(
    coord: SboomCoordinator, info: StereoPairInfo, now: float
) -> dict[str, Any]:
    """Report this speaker minus its partner, aligned on HA's monotonic clock.

    Subtracting two whole-second positions adds up to a second of quantization
    error. Unknown reporting and transport delays preclude a total error bound.
    """
    result: dict[str, Any] = {
        "kind": "unknown",
        "position_delta_sec": None,
        "quantization_sec": 1,
        "network_delay_known": False,
        "reason": "unconfirmed_membership",
        "dissolve_latency_sec": None,
        "dissolve_reason": "no_transition_timestamps",
    }
    peer = info.partner
    device = coord.device_state
    if info.status == "unpaired" and device:
        if "invalid_multiroom_mode" in (device.stereo_fields_present or ()):
            return result
        mode = device.multiroom_mode
        if mode == "MULTIROOM":
            result.update(kind="temporary_group", reason="group_members_unknown")
        elif mode == "NONE":
            result.update(kind="none", reason="not_grouped")
        return result
    if info.status == "confirmed" and peer is not None:
        result["kind"] = "stereo_pair"
        left, right = coord.track, peer.track
        result["reason"] = _unavailable(coord, peer, now)
        if result["reason"] is None:
            result["position_delta_sec"] = round(
                left.position_sec
                - right.position_sec
                + (right.received_monotonic - left.received_monotonic) * left.playback_speed,
                1,
            )
    return result
