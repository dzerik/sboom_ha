"""Shared card/panel state. No additional speaker connections or cloud calls."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from ._schedule import alarm_events, reminder_events, timer_events
from .const import DOMAIN
from .helpers import sber_device_id
from .stereo import resolve_stereo
from .stereo_player import StereoTarget, stereo_registry

_KEY = f"{DOMAIN}.player_tools"
_LOGGER = logging.getLogger(__name__)
_LEVELS = {"day": 35, "night": 12, "kids": 20}
_KINDS = ("track", "artist", "release", "playlist", "podcast", "abook")


def schedule(members, now: datetime) -> list[dict[str, str]]:
    """One week, with the physical source intact, including timers' end times."""
    items = []
    horizon = timedelta(days=7)
    for member in members:
        dev = member.device_state
        if not dev:
            continue
        events = [
            *alarm_events(dev.alarms or [], now, horizon),
            *timer_events(dev.timers or [], member.timers_observed_at or now),
            *reminder_events(dev.reminders or {}),
        ]
        for event in events:
            at = event.end if event.category == "timer" else event.start
            if now <= at <= now + horizon:
                items.append(
                    {
                        "entry_id": member.entry.entry_id,
                        "kind": event.category,
                        "title": str(event.summary)[:256],
                        "at": at.isoformat(),
                    }
                )
    return sorted(items, key=lambda e: e["at"])[:100]


def _edit(data: dict, msg: dict) -> dict:
    if "profiles" in msg:
        levels = msg["profiles"]
        if (
            not isinstance(levels, dict)
            or levels.keys() != _LEVELS.keys()
            or any(type(n) is not int or not 0 <= n <= 100 for n in levels.values())
        ):
            raise ValueError("Укажите громкость для каждого профиля от 0 до 100.")
        return {**data, "profiles": levels.copy()}
    item = msg.get("favorite", msg.get("remove"))
    if not isinstance(item, dict):
        raise ValueError("Не указан объект каталога.")
    ident = item.get("id")
    kind = item.get("kind")
    if kind not in _KINDS or not isinstance(ident, str) or not re.fullmatch(r"[0-9]{1,64}", ident):
        raise ValueError("Некорректный идентификатор каталога.")
    items = [i for i in data.get("favorites", []) if (i["kind"], i["id"]) != (kind, ident)]
    if "favorite" in msg:
        if len(items) >= 100:
            raise ValueError("В избранном уже 100 записей.")
        title, subtitle, pinned = (
            item.get("title"),
            item.get("subtitle", ""),
            item.get("pinned", False),
        )
        if (
            not isinstance(title, str)
            or not title.strip()
            or len(title) > 256
            or not isinstance(subtitle, str)
            or len(subtitle) > 256
            or not isinstance(pinned, bool)
        ):
            raise ValueError("Проверьте название и параметры записи.")
        items.insert(
            0,
            {
                "kind": kind,
                "id": ident,
                "title": title.strip(),
                "subtitle": subtitle,
                "pinned": pinned,
            },
        )
    return {**data, "favorites": items}


def player_entity(hass, target):
    pair = isinstance(target, StereoTarget)
    entry = target.members[0].entry if pair else target.entry
    uid = f"stereo_{target.pair_id}" if pair else sber_device_id(entry)
    return next(
        (
            e
            for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            if e.entity_id.startswith("media_player.") and e.unique_id == f"{DOMAIN}_{uid}"
        ),
        None,
    )


@dataclass
class Timer:
    until: datetime
    handle: asyncio.TimerHandle
    user_id: str
    members: list[str]


class PlayerTools:
    """One lock for shared HA storage, one deadline per playback destination."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store = Store(hass, 1, _KEY, private=True)
        self.lock = asyncio.Lock()
        self.users: dict[str, dict] = {}
        self.timers: dict[str, Timer] = {}
        self.loaded = False

    async def load(self) -> None:
        async with self.lock:
            if self.loaded:
                return
            data = await self.store.async_load() or {}
            self.users = data.get("users", {})
            for key, row in data.get("timers", {}).items():
                until = datetime.fromisoformat(row["until"])
                if datetime.now(UTC) < until <= datetime.now(UTC) + timedelta(hours=1):
                    self._arm(key, until, row["user_id"], row["members"])
            self.loaded = True

    def close(self) -> None:
        for timer in self.timers.values():
            timer.handle.cancel()
        self.timers.clear()

    def _arm(self, key: str, until: datetime, user_id: str, members: list[str]) -> None:
        def fire():
            self.hass.async_create_task(self.expire(key, timer))

        seconds = (until - datetime.now(UTC)).total_seconds()
        timer = Timer(until, asyncio.get_running_loop().call_later(seconds, fire), user_id, members)
        self.timers[key] = timer

    def _rows(self) -> dict:
        return {
            k: {"until": t.until.isoformat(), "members": t.members, "user_id": t.user_id}
            for k, t in self.timers.items()
        }

    async def expire(self, key: str, timer: Timer) -> None:
        async with self.lock:
            if self.timers.get(key) is not timer:
                return
            self.timers.pop(key)
            timer.handle.cancel()
            try:
                await self.store.async_save({"users": self.users, "timers": self._rows()})
            except Exception:
                _LOGGER.exception("Ошибка сохранения после истечения таймера сна")
            registry = stereo_registry(self.hass)
            if key.startswith("pair:"):
                target = registry.resolve_target(key[5:])
                if not target or sorted(c.entry.entry_id for c in target.members) != timer.members:
                    return
            else:
                target = registry.coordinators.get(timer.members[0])
                if (
                    not target
                    or resolve_stereo(target).status != "unpaired"
                    or key != f"entry:{sber_device_id(target.entry)}"
                ):
                    return
            player = player_entity(self.hass, target)
            if player:
                try:
                    await self.hass.services.async_call(
                        "media_player",
                        "media_pause",
                        {"entity_id": player.entity_id},
                        blocking=True,
                        context=Context(user_id=timer.user_id),
                    )
                except Exception:
                    _LOGGER.exception("Таймер сна не смог приостановить воспроизведение")

    async def snapshot(self, user: Any, target: Any, msg: dict) -> dict:
        await self.load()
        async with self.lock:
            registry = stereo_registry(self.hass)
            pair = isinstance(target, StereoTarget)
            members = target.members if pair else [target]
            if pair and registry.resolve_target(target.pair_id) != target:
                raise ValueError("Состав стереопары изменился.")
            if not pair and registry.coordinators.get(target.entry.entry_id) is not target:
                raise ValueError("Колонка недоступна.")
            player = player_entity(self.hass, target)
            if not player or not user.permissions.check_entity(player.entity_id, "read"):
                raise PermissionError
            # A physical member and its pair share one timer. Read schedules only
            # from the explicitly requested target.
            group = (
                target
                if pair
                else next((p for p in registry.targets() if target in p.members), None)
            )
            key = f"pair:{group.pair_id}" if group else f"entry:{sber_device_id(target.entry)}"
            settings = self.users.get(user.id, {})
            if "minutes" in msg:
                minutes = msg["minutes"]
                if type(minutes) is not int or minutes not in (0, 15, 30, 45, 60):
                    raise ValueError("Недопустимый интервал сна.")
                owner = player_entity(self.hass, group) if group else player
                if not owner or not user.permissions.check_entity(owner.entity_id, "control"):
                    raise PermissionError
                if minutes and not group and resolve_stereo(target).status != "unpaired":
                    raise ValueError("Дождитесь подтверждения состава стереопары.")
                ids = sorted(m.entry.entry_id for m in (group.members if group else members))
                rows = self._rows()
                rows.pop(key, None)
                if minutes:
                    until = datetime.now(UTC) + timedelta(minutes=minutes)
                    rows[key] = {"until": until.isoformat(), "members": ids, "user_id": user.id}
                await self.store.async_save({"users": self.users, "timers": rows})
                if old := self.timers.pop(key, None):
                    old.handle.cancel()
                if minutes:
                    self._arm(key, until, user.id, ids)
            elif {"profiles", "favorite", "remove"} & msg.keys():
                settings = _edit(settings, msg)
                users = {**self.users, user.id: settings}
                await self.store.async_save({"users": users, "timers": self._rows()})
                self.users = users
            timer = self.timers.get(key)
            return {
                "device_id": player.device_id,
                "schedule": schedule(members, datetime.now(UTC)),
                "profiles": settings.get("profiles", _LEVELS),
                "favorites": settings.get("favorites", []),
                "sleep_until": timer.until.isoformat() if timer else None,
                "connected": all(m.connected for m in members),
                "speakers": [
                    {"entry_id": m.entry.entry_id, "connected": m.connected} for m in members
                ],
            }


def get_tools(hass: HomeAssistant) -> PlayerTools:
    if _KEY not in hass.data:
        hass.data[_KEY] = PlayerTools(hass)
    return hass.data[_KEY]
