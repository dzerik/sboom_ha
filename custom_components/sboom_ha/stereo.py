"""Read native stereo configuration and protect independent playback starts."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from salute_client.sboom import validate_before_send
from salute_mapper import stereo_playback as playback
from salute_mapper.stereo import Member, native_id, resolve_pair
from salute_mapper.stereo import text as _text
from salute_mapper.stereo_identity import pair_digest

from .const import CONF_DEVICE_ID, CONF_DEVICE_MODEL, CONF_HOST, DOMAIN
from .helpers import sber_device_id

if TYPE_CHECKING:
    from .coordinator import SboomCoordinator

_PLAYBACK_DATA = f"{DOMAIN}_stereo_playback"
_OBSERVED_PEERS = f"{DOMAIN}_stereo_observed_peers"
_RESERVATION_SECONDS = 15.0
TRACK_COMMANDS = frozenset({
    "prev", "previous", "next",
    "like", "remove_like", "dislike", "remove_dislike", "shuffle", "repeat", "playback_speed", "seek",
})
_INVALID_STEREO_FIELDS = frozenset(
    {
        "invalid_stereo_pair_device",
        "invalid_stereo_pair_channel",
        "invalid_stereo_pair_active",
    }
)


@dataclass(frozen=True)
class StereoPairInfo:
    """Configured topology; activity and connectivity are independent of status."""

    status: str
    device_id: str | None
    partner_device_id: str | None
    partner: SboomCoordinator | None
    channel: str | None
    members: tuple[str, ...]
    pair_key: tuple[str, str] | None
    peer_format: str = "unknown"
    match_count: int = 0


class StereoPlaybackError(HomeAssistantError):
    """A visible, structured refusal before any native playback command."""

    def __init__(self, code: str, reason: str, details: dict[str, Any]) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.details = details


@dataclass
class _PairPlayback:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    owner: str | None = None
    pair_target: bool = False
    replacing: bool = False
    reserved_until: float = 0.0
    started_at: float = 0.0
    before: dict[str, tuple[str | None, int | None, str | None]] = field(default_factory=dict)
    resume: bool = False

    def confirmed(self, first: SboomCoordinator, second: SboomCoordinator) -> bool:
        """Only native reports from both sides can end a pair reservation early."""
        if not self.pair_target or not self.before:
            return False
        for member in (first, second):
            track = member.track
            previous = self.before.get(member.entry.entry_id)
            if (not previous or not track or not track.track_id or track.buffering
                    or not track.playing_known
                    or (getattr(member, "playback_updated_at", None) or 0) <= self.started_at):
                return False
            switched_queue = track.playlist_id and track.playlist_id != previous[2]
            resumed = self.resume and track.position_ts_ms and track.position_ts_ms != previous[1]
            if track.track_id == previous[0] and not (switched_queue or resumed):
                return False
        return first.track.track_id == second.track.track_id and first.track.playing == second.track.playing


def _raw_peer(coord: SboomCoordinator | None) -> Any:
    return getattr(getattr(coord, "device_state", None), "stereo_pair_device", None)


def _observed_peers(coord: SboomCoordinator, entries: list[Any]) -> dict[str, str]:
    """Retain observed native edges across unload/startup until an explicit update.

    The cache never confirms a pair: confirmation still requires both live raw
    references. Native identity changes and removed entries discard old edges.
    """
    cache = coord.hass.data.setdefault(_OBSERVED_PEERS, {})
    entry_ids = {entry.entry_id for entry in entries}
    for entry_id in tuple(cache):
        if entry_id not in entry_ids:
            cache.pop(entry_id)
    for entry in entries:
        identity = _text(sber_device_id(entry))
        previous = cache.get(entry.entry_id)
        if previous is not None and previous[0] != identity:
            cache.pop(entry.entry_id)
        runtime = getattr(entry, "runtime_data", None)
        state = getattr(runtime, "device_state", None)
        if state is None:
            continue
        raw_peer = getattr(state, "stereo_pair_device", None)
        peer = _text(raw_peer)
        present = getattr(state, "stereo_fields_present", None)
        if present and "invalid_stereo_pair_device" in present:
            continue
        if peer:
            cache[entry.entry_id] = (identity, peer)
        elif raw_peer in (None, "") and (present is None or "stereo_pair_device" in present):
            cache.pop(entry.entry_id, None)
    return {entry_id: observed[1] for entry_id, observed in cache.items()}


def _invalid_state(coord: SboomCoordinator | None) -> bool:
    state = getattr(coord, "device_state", None)
    present = getattr(state, "stereo_fields_present", None) or ()
    return not _INVALID_STEREO_FIELDS.isdisjoint(present)


def _member(entry: Any, runtime: SboomCoordinator | None) -> Member:
    state = getattr(runtime, "device_state", None)
    raw_peer = _raw_peer(runtime)
    peer = _text(raw_peer)
    return Member(
        serial=native_id(entry.data.get(CONF_DEVICE_ID), entry.data.get(CONF_HOST)),
        model=_text(entry.data.get(CONF_DEVICE_MODEL)),
        peer=peer,
        channel=_text(getattr(state, "stereo_pair_channel", None)),
        active=getattr(state, "stereo_pair_active", None) is True,
        loaded=runtime is not None,
        invalid=_invalid_state(runtime) or (raw_peer not in (None, "") and not peer),
    )


def resolve_stereo(coord: SboomCoordinator) -> StereoPairInfo:
    """Resolve native links and attach the live HA partner to the result."""
    own = coord.entry.entry_id
    entries = {item.entry_id: item for item in coord.hass.config_entries.async_entries(DOMAIN)}
    entries.setdefault(own, coord.entry)
    members = {
        key: _member(entry, coord if key == own else getattr(entry, "runtime_data", None))
        for key, entry in entries.items()
    }
    info = resolve_pair(own, members, _observed_peers(coord, list(entries.values())))
    partner = entries.get(info.partner_entry_id)
    return StereoPairInfo(
        info.status,
        info.device_id,
        info.partner_device_id,
        getattr(partner, "runtime_data", None),
        info.channel,
        info.members,
        info.pair_key,
        info.peer_format,
        info.match_count,
    )


def _entity_id(coord: SboomCoordinator, entry_id: str) -> str | None:
    """Look up the physical player by unique ID so user renames remain authoritative."""
    entry = next(
        (
            item
            for item in coord.hass.config_entries.async_entries(DOMAIN)
            if item.entry_id == entry_id
        ),
        None,
    )
    if entry is None:
        return None
    identity = _text(sber_device_id(entry))
    if identity is None:
        return None
    registry = er.async_get(coord.hass)
    return next(
        (
            entity.entity_id
            for entity in er.async_entries_for_config_entry(registry, entry_id)
            if entity.entity_id.startswith("media_player.")
            and entity.unique_id == f"{DOMAIN}_{identity}"
            and getattr(entity, "platform", DOMAIN) == DOMAIN
        ),
        None,
    )


def _freshness_limit(coord: SboomCoordinator) -> float:
    interval = getattr(coord, "update_interval", None)
    seconds = interval.total_seconds() if interval is not None else 0.0
    return max(30.0, 3 * seconds)


def _stale(coord: SboomCoordinator, now: float) -> bool:
    updated = getattr(coord, "stereo_updated_at", None)
    return updated is not None and now - updated > _freshness_limit(coord)


def _playback_stale(coord: SboomCoordinator, now: float) -> bool:
    updated = getattr(coord, "playback_updated_at", None)
    if updated is None:
        updated = getattr(coord.track, "received_monotonic", None)
    return updated is not None and now - updated > _freshness_limit(coord)


def playback_snapshot(coord: SboomCoordinator, now: float) -> playback.Playback:
    """Adapt one HA poll without extrapolating playback progress."""
    state = getattr(coord, "device_state", None)
    track = getattr(coord, "track", None)
    return playback.Playback(
        mode=_text(getattr(state, "multiroom_mode", None)),
        pair_active=getattr(state, "stereo_pair_active", None) is True,
        connected=bool(getattr(coord, "connected", False)),
        track=playback.Track(
            track_id=_text(getattr(track, "track_id", None)),
            playing=bool(getattr(track, "playing", False)),
            playing_known=bool(getattr(track, "playing_known", False)),
            buffering=bool(getattr(track, "buffering", False)),
            duration=getattr(track, "duration_sec", None),
            position=getattr(track, "position_sec", None),
        ) if track is not None else None,
        invalid_mode="invalid_multiroom_mode" in (getattr(state, "stereo_fields_present", None) or ()),
        state_stale=_stale(coord, now),
        track_stale=track is not None and _playback_stale(coord, now),
    )


_ROUTE_REASONS = {
    "stereo_pair_conflict": "У колонок стереопары несовместимые роли или разные активные треки.",
    "stereo_route_unknown": "Выбранная колонка не может принять команду стереопары. Обновите состояние пары.",
}
_START_REASONS = {
    "stereo_partner_busy": "Другая колонка стереопары уже воспроизводит или загружает музыку. Приостановите её перед отдельным запуском.",
    "stereo_partner_offline": "Другая колонка стереопары недоступна. Подключите её перед запуском.",
    "stereo_partner_unknown": "Состояние воспроизведения другой колонки стереопары ещё неизвестно. Дождитесь получения метаданных.",
    "stereo_member_offline": "Выбранная колонка стереопары недоступна. Подключите её перед запуском.",
    "stereo_member_unknown": "Дождитесь получения метаданных выбранной колонки стереопары.",
    "stereo_member_busy": "В стереопаре уже воспроизводится или загружается музыка. Сначала приостановите её.",
    "stereo_partner_stale": "Данные стереопары устарели. Дождитесь обновления состояния обеих колонок.",
    "stereo_member_stale": "Данные выбранной колонки стереопары устарели. Дождитесь обновления.",
    "stereo_pair_unresolved": "Партнёр стереопары не найден среди загруженных колонок. Добавьте или подключите его перед запуском.",
    "stereo_pair_conflict": "Конфигурации колонок стереопары противоречат друг другу. Проверьте состав пары.",
}


def pair_route_error(
    coord: SboomCoordinator, partner: SboomCoordinator
) -> StereoPlaybackError | None:
    """Validate a single endpoint for a confirmed pair, independent of start/stop."""
    now = monotonic()
    code = playback.route_error(playback_snapshot(coord, now), playback_snapshot(partner, now))
    if not code:
        return None
    details = {"status": "confirmed", "partner_entry_id": partner.entry.entry_id}
    return StereoPlaybackError(code, _ROUTE_REASONS[code], details)


def pair_track_finished(master: SboomCoordinator, slave: SboomCoordinator) -> bool:
    now = monotonic()
    return playback.track_finished(playback_snapshot(master, now), playback_snapshot(slave, now))


def _playback_error(
    coord: SboomCoordinator,
    info: StereoPairInfo,
    *,
    pair_target: bool = False,
    pair_id: str | None = None,
    replacing: bool = False,
) -> StereoPlaybackError | None:
    details = {
        "status": info.status,
        "partner_entry_id": getattr(getattr(info.partner, "entry", None), "entry_id", None),
        "partner_device_id": info.partner_device_id,
    }
    if pair_target and (
        info.status != "confirmed"
        or info.pair_key is None
        or (pair_id is not None and pair_digest(info.pair_key) != pair_id)
        or getattr(
            coord.hass.config_entries.async_get_entry(coord.entry.entry_id), "runtime_data", None
        )
        is not coord
    ):
        return StereoPlaybackError(
            "stereo_pair_conflict",
            "Состав выбранной стереопары изменился или не подтверждён. Обновите список устройств.",
            details,
        )
    if info.status == "unpaired":
        return None
    partner = info.partner
    if pair_target and partner is not None and (error := pair_route_error(coord, partner)):
        return error
    now = monotonic()
    code = playback.start_error(
        info.status,
        playback_snapshot(coord, now),
        playback_snapshot(partner, now) if partner else None,
        pair_target=pair_target,
        replacing=replacing,
    )
    if code == "stereo_pair_incomplete":
        reason = (
            "Вторая колонка не подтвердила обратную связь с этой колонкой."
            if _text(_raw_peer(coord))
            else "Эта колонка не передала идентификатор второй колонки."
        )
        return StereoPlaybackError(
            code, f"{reason} Проверьте обе колонки в SBoom и состав пары в Салюте.", details,
        )
    if code:
        return StereoPlaybackError(code, _START_REASONS[code], details)
    reservation = coord.hass.data.get(_PLAYBACK_DATA, {}).get(info.pair_key)
    if (
        reservation
        and (pair_target or reservation.pair_target or reservation.owner != coord.entry.entry_id)
        and reservation.reserved_until > now
        and not reservation.confirmed(coord, partner)
    ):
        return StereoPlaybackError(
            "stereo_partner_reserved",
            "В стереопаре уже запускается музыка. Дождитесь обновления состояния.",
            details,
        )
    return None


def replaceable_track_id(coord: SboomCoordinator, pair_id: str) -> str | None:
    """Only replace a synchronized track through the confirmed master."""
    info = resolve_stereo(coord)
    if _playback_error(coord, info, pair_target=True, pair_id=pair_id, replacing=True):
        return None
    partner = info.partner
    if not partner:
        return None
    now = monotonic()
    return playback.replaceable_track_id(playback_snapshot(coord, now), playback_snapshot(partner, now))


def pair_start_error(coord: SboomCoordinator) -> StereoPlaybackError | None:
    """Apply the same checks as a logical pair start, without reserving the pair."""
    return _playback_error(coord, resolve_stereo(coord), pair_target=True)


def stereo_attributes(coord: SboomCoordinator) -> dict[str, Any]:
    """Allowlisted topology and playback availability for HA entities and websocket UI."""
    info = resolve_stereo(coord)
    state = coord.device_state
    active = getattr(state, "stereo_pair_active", None)
    partner_entry_id = next(
        (member for member in info.members if member != coord.entry.entry_id),
        None,
    )
    error = _playback_error(coord, info)
    return {
        "stereo_pair_status": info.status,
        "stereo_pair_active": active if isinstance(active, bool) else None,
        "stereo_pair_channel": info.channel,
        "stereo_pair_device": _text(_raw_peer(coord)),
        "stereo_partner_entry_id": partner_entry_id,
        "stereo_partner_entity_id": _entity_id(coord, partner_entry_id)
        if partner_entry_id
        else None,
        "stereo_members": [
            entity_id for member in info.members if (entity_id := _entity_id(coord, member))
        ],
        "stereo_pair_entry_ids": list(info.members),
        "stereo_playback_blocked": error is not None,
        "stereo_playback_block_code": error.code if error else None,
        "stereo_playback_block_reason": error.reason if error else None,
    }


def verify_selection(coord: SboomCoordinator, expected: StereoPairInfo) -> StereoPairInfo:
    """Reject changed entries, even if a reload reused both serial numbers."""
    current = resolve_stereo(coord)
    if (
        getattr(coord.entry, "runtime_data", None) is not coord
        or current.status != expected.status
        or current.pair_key != expected.pair_key
        or current.partner is not expected.partner
    ):
        raise StereoPlaybackError(
            "stereo_pair_conflict",
            "Состав стереопары изменился. Обновите список устройств.",
            {"status": current.status},
        )
    return current


def _selected_playback(
    coord: SboomCoordinator, pair_id: str
) -> tuple[playback.Playback, playback.Playback] | None:
    info = resolve_stereo(coord)
    if (info.status != "confirmed" or not info.pair_key
            or pair_digest(info.pair_key) != pair_id or not info.partner):
        return None
    now = monotonic()
    return playback_snapshot(coord, now), playback_snapshot(info.partner, now)


def control_track_id(coord: SboomCoordinator, pair_id: str) -> str | None:
    reports = _selected_playback(coord, pair_id)
    return playback.control_track_id(*reports) if reports else None


def pair_play_action(coord: SboomCoordinator, pair_id: str) -> str:
    reports = _selected_playback(coord, pair_id)
    return playback.play_action(*reports) if reports else "play"


@contextmanager
def stereo_command(coord: SboomCoordinator, pair_id: str, action: str) -> Iterator[None]:
    """Validate the route and pin track-dependent commands until the socket write."""
    expected = resolve_stereo(coord)
    needs_track = action in TRACK_COMMANDS
    track_id = control_track_id(coord, pair_id) if needs_track else None

    def check() -> None:
        current = verify_selection(coord, expected)
        if (current.status != "confirmed" or not current.pair_key
                or pair_digest(current.pair_key) != pair_id or not current.partner
                or not coord.connected or not current.partner.connected):
            raise StereoPlaybackError("stereo_pair_unavailable", "Стереопара недоступна.", {})
        if error := pair_route_error(coord, current.partner):
            raise error

        if needs_track and (not track_id or control_track_id(coord, pair_id) != track_id):
            raise StereoPlaybackError("stereo_track_changed", "Дождитесь общего трека на обеих колонках.", {})

    check()
    with validate_before_send(check):
        yield


@asynccontextmanager
async def async_stereo_playback(
    coord: SboomCoordinator, *, pair_id: str | None = None, replace_track_id: str | None = None,
    resume: bool = False,
) -> AsyncIterator[None]:
    """Serialize paired native commands and reserve successful starts until metadata arrives."""
    info = resolve_stereo(coord)
    resume_id = control_track_id(coord, pair_id) if resume and pair_id else None
    restart = bool(resume_id and info.partner and pair_track_finished(coord, info.partner))

    def check() -> None:
        current = verify_selection(coord, info)
        if resume_id and (
            control_track_id(coord, pair_id) != resume_id
            or pair_track_finished(coord, current.partner) != restart
        ):
            raise StereoPlaybackError("stereo_track_changed", "Текущий трек изменился.", {})
        if replace_track_id is not None:
            if not pair_id or not replace_track_id or replaceable_track_id(coord, pair_id) != replace_track_id:
                raise StereoPlaybackError(
                    "stereo_track_changed", "Текущий трек или состав пары изменился.", {}
                )
            return
        error = _playback_error(coord, current, pair_target=pair_id is not None, pair_id=pair_id)
        if error:
            raise error

    check()
    if info.status == "unpaired":
        with validate_before_send(check):
            yield
        return
    if info.pair_key is None:
        raise StereoPlaybackError("stereo_pair_conflict", "Пара не подтверждена.", {})
    playback = coord.hass.data.setdefault(_PLAYBACK_DATA, {}).setdefault(
        info.pair_key, _PairPlayback()
    )
    if playback.replacing or (replace_track_id is not None and playback.lock.locked()):
        raise StereoPlaybackError("stereo_partner_reserved", "Уже выполняется смена музыки.", {})
    async with playback.lock:
        playback.replacing = replace_track_id is not None
        try:
            check()
            started_at = monotonic()
            before = {
                c.entry.entry_id: (
                    c.track.track_id, getattr(c.track, "position_ts_ms", None), getattr(c.track, "playlist_id", None),
                )
                for c in (coord, info.partner) if pair_id and c and c.track
            }
            # A failed/cancelled call creates no reservation and cannot undo an earlier ACK.
            with validate_before_send(check):
                yield
            playback.before = before
            playback.started_at = started_at
            playback.resume = resume
            playback.owner = coord.entry.entry_id
            playback.pair_target = pair_id is not None
            playback.reserved_until = monotonic() + _RESERVATION_SECONDS
        finally:
            playback.replacing = False
