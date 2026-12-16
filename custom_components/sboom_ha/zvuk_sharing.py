"""Deliberate, revocable sharing of four counts and five commands for one HA speaker."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from homeassistant.exceptions import HomeAssistantError

from ._ha_helpers import iter_coordinators
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
_LISTENERS = f"{DOMAIN}.zvuk_listeners"
_COMMANDS = {
    "favorite": ("favorite", True),
    "unfavorite": ("favorite", False),
    "hide": ("hide", True),
    "unhide": ("hide", False),
}


def speaker(hass, entry_id):
    return next(
        (coord for entry, coord in iter_coordinators(hass) if entry.entry_id == entry_id), None
    )


def track_on(coord):
    from .zvuk_entities import current_zvuk_track_id

    return current_zvuk_track_id(coord)


def subscribe_shared(hass, entry_id: str, callback: Callable[[], None]) -> Callable[[], None]:
    listeners = hass.data.setdefault(_LISTENERS, {})
    bucket = listeners.setdefault(entry_id, set())
    bucket.add(callback)

    def unsubscribe():
        bucket.discard(callback)
        if not bucket and listeners.get(entry_id) is bucket:
            listeners.pop(entry_id, None)

    return unsubscribe


def notify_shared(hass, entry_id):
    for callback in tuple(hass.data.get(_LISTENERS, {}).get(entry_id, ())):
        try:
            callback()
        except Exception:
            _LOGGER.warning("Не удалось обновить сущности Zvuk")


async def may_share(hass, owner):
    user = await hass.auth.async_get_user(owner)
    return bool(user and user.id == owner and user.is_active and user.is_admin)


async def shared_counts(hass, entry_id: str) -> dict[str, int] | None:
    """No personal identifiers or listening history may be read from entities."""
    from .music_account import get_accounts

    try:
        accounts = get_accounts(hass)
        binding = await accounts.binding(entry_id)
        if (
            binding
            and await may_share(hass, binding[0])
            and binding == await accounts.binding(entry_id)
        ):
            return binding[2]
    except Exception:
        return None
    return None


async def press_shared(hass, entry_id: str, action: str, track_id: str | None) -> None:
    """Reject stale buttons, revocations and track changes even while waiting for the API."""
    from .music_account import get_accounts

    accounts = get_accounts(hass)
    try:
        async with asyncio.timeout(45):
            binding = await accounts.binding(entry_id)
            if not binding:
                raise ValueError
            owner, revision, _ = binding
            if action == "refresh":
                msg = {"action": "sync"}
            else:
                command, enabled = _COMMANDS[action]
                if not track_id:
                    raise ValueError
                msg = {
                    "action": command,
                    "kind": "track",
                    "content_id": track_id,
                    "enabled": enabled,
                }

            async def guard():
                if not await may_share(hass, owner):
                    raise ValueError
                coord = speaker(hass, entry_id)
                if coord is None or (action != "refresh" and track_on(coord) != track_id):
                    raise ValueError

            await accounts.request(
                owner, {**msg, "revision": revision}, shared_entry_id=entry_id, guard=guard
            )
    except Exception:
        raise HomeAssistantError("Проверьте доступ к Zvuk и текущий трек колонки.") from None
