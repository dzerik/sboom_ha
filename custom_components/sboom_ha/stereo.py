"""Read native stereo configuration and protect independent playback starts."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .helpers import sber_device_id

if TYPE_CHECKING:
    from .coordinator import SboomCoordinator

_PLAYBACK_DATA = f"{DOMAIN}_stereo_playback"
_OBSERVED_PEERS = f"{DOMAIN}_stereo_observed_peers"
_RESERVATION_SECONDS = 15.0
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
    reserved_until: float = 0.0


def _text(value: Any) -> str | None:
    """Keep IDs literal; neither bools nor whitespace are native identities."""
    return value if isinstance(value, str) and value.strip() else None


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
        if identity and peer:
            cache[entry.entry_id] = (identity, peer)
        elif raw_peer in (None, "") and (present is None or "stereo_pair_device" in present):
            cache.pop(entry.entry_id, None)
    return {entry_id: observed[1] for entry_id, observed in cache.items()}


def _invalid_state(coord: SboomCoordinator | None) -> bool:
    state = getattr(coord, "device_state", None)
    present = getattr(state, "stereo_fields_present", None) or ()
    return not _INVALID_STEREO_FIELDS.isdisjoint(present)


def resolve_stereo(coord: SboomCoordinator) -> StereoPairInfo:
    """Resolve only explicit native IDs, including inbound one-sided references."""
    entry = coord.entry
    device_id = _text(sber_device_id(entry))
    state = coord.device_state
    channel = _text(getattr(state, "stereo_pair_channel", None))
    raw_peer = _raw_peer(coord)
    entries = list(coord.hass.config_entries.async_entries(DOMAIN))
    if not any(item.entry_id == entry.entry_id for item in entries):
        entries.append(entry)
    observed_peers = _observed_peers(coord, entries)
    peer_id = _text(raw_peer) or observed_peers.get(entry.entry_id)
    by_id: dict[str, list[Any]] = {}
    for item in entries:
        identity = _text(sber_device_id(item))
        if identity:
            by_id.setdefault(identity, []).append(item)

    def inbound(identity: str | None) -> list[Any]:
        return [
            item
            for item in entries
            if identity is not None
            and observed_peers.get(item.entry_id) == identity
            and _text(sber_device_id(item)) != identity
        ]

    claims = inbound(device_id)
    peer_entry = None
    if peer_id and len(by_id.get(peer_id, [])) == 1:
        peer_entry = by_id[peer_id][0]
    elif peer_id is None and len(claims) == 1:
        peer_entry = claims[0]
        peer_id = _text(sber_device_id(peer_entry))
    partner = getattr(peer_entry, "runtime_data", None)
    members = (
        tuple(sorted({entry.entry_id, peer_entry.entry_id})) if peer_entry else (entry.entry_id,)
    )
    pair_key = (
        tuple(sorted((device_id, peer_id)))
        if device_id and peer_id and device_id != peer_id
        else None
    )

    def result(status: str) -> StereoPairInfo:
        return StereoPairInfo(
            status,
            device_id,
            peer_id,
            partner,
            channel,
            () if status == "unpaired" else members,
            pair_key,
        )

    if _invalid_state(coord):
        return result("conflict")
    if raw_peer is not None and raw_peer != "" and _text(raw_peer) is None:
        return result("conflict")
    if peer_id is None and not claims:
        configured = getattr(state, "stereo_pair_active", None) is True or channel is not None
        return result("incomplete" if configured else "unpaired")
    if device_id is None:
        return result("unresolved")
    if peer_id == device_id or len(by_id.get(device_id, [])) != 1:
        return result("conflict")
    if peer_id and len(by_id.get(peer_id, [])) > 1:
        return result("conflict")
    # A third speaker claiming either member makes an otherwise reciprocal pair ambiguous.
    if any(item.entry_id != getattr(peer_entry, "entry_id", None) for item in claims):
        return result("conflict")
    if any(item.entry_id != entry.entry_id for item in inbound(peer_id)):
        return result("conflict")
    if peer_entry is None or partner is None:
        return result("unresolved")
    if _invalid_state(partner):
        return result("conflict")
    partner_raw = _raw_peer(partner)
    if partner_raw is not None and partner_raw != "" and _text(partner_raw) is None:
        return result("conflict")
    if _text(partner_raw) not in (None, device_id):
        return result("conflict")
    if _text(raw_peer) is None or _text(partner_raw) is None:
        return result("incomplete")
    partner_channel = _text(getattr(partner.device_state, "stereo_pair_channel", None))
    # Native JSON enums are not proven. Only recognize literal L/R, not guessed numbers.
    if channel and partner_channel:
        known = {"left", "right"}
        if channel.casefold() in known and partner_channel.casefold() in known:
            if channel.casefold() == partner_channel.casefold():
                return result("conflict")
    return result("confirmed")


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


def _playback_error(coord: SboomCoordinator, info: StereoPairInfo) -> StereoPlaybackError | None:
    if info.status == "unpaired":
        return None
    details = {
        "status": info.status,
        "partner_entry_id": getattr(getattr(info.partner, "entry", None), "entry_id", None),
        "partner_device_id": info.partner_device_id,
    }
    partner = info.partner
    track = getattr(partner, "track", None)
    if (
        partner
        and getattr(partner, "connected", False)
        and (getattr(track, "playing", False) or getattr(track, "buffering", False))
    ):
        return StereoPlaybackError(
            "stereo_partner_busy",
            "Другая колонка стереопары уже воспроизводит или загружает музыку. Приостановите её перед отдельным запуском.",
            details,
        )
    if info.status != "confirmed":
        reasons = {
            "incomplete": "Конфигурация стереопары неполная. Дождитесь подтверждения обеих колонок.",
            "unresolved": "Партнёр стереопары не найден среди загруженных колонок. Добавьте или подключите его перед запуском.",
            "conflict": "Конфигурации колонок стереопары противоречат друг другу. Проверьте состав пары.",
        }
        return StereoPlaybackError(f"stereo_pair_{info.status}", reasons[info.status], details)
    if not getattr(partner, "connected", False):
        return StereoPlaybackError(
            "stereo_partner_offline",
            "Другая колонка стереопары недоступна. Подключите её перед запуском.",
            details,
        )
    if track is None:
        return StereoPlaybackError(
            "stereo_partner_unknown",
            "Состояние воспроизведения другой колонки стереопары ещё неизвестно. Дождитесь получения метаданных.",
            details,
        )
    now = monotonic()
    metadata_at = getattr(partner, "playback_updated_at", None)
    if metadata_at is None:
        metadata_at = getattr(track, "received_monotonic", None)
    if (
        _stale(coord, now)
        or _stale(partner, now)
        or (metadata_at is not None and now - metadata_at > _freshness_limit(partner))
    ):
        return StereoPlaybackError(
            "stereo_partner_stale",
            "Данные стереопары устарели. Дождитесь обновления состояния обеих колонок.",
            details,
        )
    playback = coord.hass.data.get(_PLAYBACK_DATA, {}).get(info.pair_key)
    if playback and playback.owner != coord.entry.entry_id and playback.reserved_until > now:
        return StereoPlaybackError(
            "stereo_partner_reserved",
            "На другой колонке стереопары уже запускается музыка. Дождитесь обновления состояния.",
            details,
        )
    return None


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
        "stereo_playback_block_reason": error.reason if error else None,
    }


@asynccontextmanager
async def async_stereo_playback(coord: SboomCoordinator) -> AsyncIterator[None]:
    """Serialize paired native commands and reserve successful starts until metadata arrives."""
    info = resolve_stereo(coord)
    if info.status == "unpaired":
        yield
        return
    if info.pair_key is None:
        error = _playback_error(coord, info)
        if error:
            raise error
        return
    playback = coord.hass.data.setdefault(_PLAYBACK_DATA, {}).setdefault(
        info.pair_key, _PairPlayback()
    )
    async with playback.lock:
        # The peer may have changed state while this request waited for a native command.
        current = resolve_stereo(coord)
        error = _playback_error(coord, current)
        if error:
            raise error
        if current.pair_key != info.pair_key:
            raise StereoPlaybackError(
                "stereo_pair_conflict",
                "Состав стереопары изменился во время запуска. Повторите команду после обновления состояния.",
                {"status": current.status, "partner_device_id": current.partner_device_id},
            )
        # A failed/cancelled call creates no reservation and cannot undo an earlier ACK.
        yield
        playback.owner = coord.entry.entry_id
        playback.reserved_until = monotonic() + _RESERVATION_SECONDS
