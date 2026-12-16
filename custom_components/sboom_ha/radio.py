"""One volatile recommendation queue per speaker or verified stereo pair."""

from __future__ import annotations

import asyncio
import logging
import re
from collections import deque
from contextlib import ExitStack, contextmanager
from time import monotonic
from typing import Any

from homeassistant.core import HomeAssistant

from ._ha_helpers import get_zvuk_client
from .api import validate_before_send
from .const import DOMAIN
from .coordinator import SboomCoordinator
from .helpers import track_position
from .player_tools import player_entity
from .stereo import replaceable_track_id, resolve_stereo
from .stereo_player import StereoTarget, stereo_registry
from .zvuk_client import ZvukClient

_LOGGER = logging.getLogger(__name__)
_KEY = f"{DOMAIN}.radio"
_TITLES = {"wave": "Моя волна", "track": "Радио по треку", "artist": "Радио по артисту"}
Target = SboomCoordinator | StereoTarget


def _key(target: Target) -> str:
    return (
        f"pair:{target.pair_id}"
        if isinstance(target, StereoTarget)
        else f"entry:{target.entry.entry_id}"
    )


def check_access(hass, user, target: Target, *, control: bool) -> None:
    player = player_entity(hass, target)
    if not user or not getattr(user, "is_active", True) or not player:
        raise PermissionError
    if not user.permissions.check_entity(player.entity_id, "read"):
        raise PermissionError
    if control and not user.permissions.check_entity(player.entity_id, "control"):
        raise PermissionError


def close_radio(hass: HomeAssistant, member: SboomCoordinator | None = None) -> None:
    """An explicit change of content or unload invalidates in-flight catalogue calls."""
    for wave in list(hass.data.get(_KEY, {}).values()):
        if member is None or member in wave.members:
            wave.close()


def affected_radio(hass, target):
    """Match both the pair and either member when checking an overriding user."""
    members = target.members if isinstance(target, StereoTarget) else [target]
    return next(
        (w for w in hass.data.get(_KEY, {}).values() if any(c in w.members for c in members)), None
    )


@contextmanager
def manual_playback(hass, target):
    """Invalidate only after the native preflight, never on a stale selection."""
    old = affected_radio(hass, target)

    def commit():
        if affected_radio(hass, target) not in (None, old):
            raise ValueError("Уже выбрана другая волна.")
        if old:
            old.close()

    with validate_before_send(commit):
        yield
    if old:
        old.close()


def _settings(msg):
    kind, seed = msg.get("kind"), msg.get("seed", "")
    if kind not in _TITLES or (kind != "wave" and not re.fullmatch("[0-9]{1,20}", seed)):
        raise ValueError("Укажите источник радио.")
    if kind == "wave" and seed:
        raise ValueError("Для волны используются только настройки настроения.")
    mood, energy, popular = msg.get("mood", 0.5), msg.get("energy", 0.5), msg.get("popular")
    for value in (mood, energy):
        if type(value) not in (int, float) or not 0 <= value <= 1:
            raise ValueError("Настроение и энергия должны быть от 0 до 1.")
    if popular is not None and (type(popular) is not int or popular not in (0, 1)):
        raise ValueError("Неизвестный режим популярности.")
    return dict(kind=kind, seed=seed, mood=mood, energy=energy, popular=popular)


class Radio:
    """Listen to actual playback. Never advance on an unconfirmed track or a paused timer."""

    def __init__(self, hass, target: Target, user_id: str, options: dict):
        self.hass = hass
        self.target = target
        self.members = target.members if isinstance(target, StereoTarget) else [target]
        self.user_id = user_id
        self.options = options
        self.queue: list[dict[str, Any]] = []
        self.recent: deque[str] = deque(maxlen=150)
        self.index = -1
        self.cursor = 0
        self.lock = asyncio.Lock()
        self.listeners = ExitStack()
        self.timer: asyncio.TimerHandle | None = None
        self.prefetch: asyncio.Task | None = None
        self.confirmed = False
        self.deadline = 0.0
        self.paused = False
        for member in self.members:
            self.listeners.callback(member.async_add_listener(self.observe))

    @property
    def current(self):
        return self.queue[self.index]["id"] if self.index >= 0 else None

    @property
    def active(self):
        return self.hass.data[_KEY].get(_key(self.target)) is self

    def snapshot(self):
        return {
            **self.options,
            "active": self.active and self.current is not None,
            "current_id": self.current,
            "tracks": list(self.queue),
            "title": _TITLES[self.options["kind"]],
        }

    def close(self):
        if self.active:
            del self.hass.data[_KEY][_key(self.target)]
        if self.timer:
            self.timer.cancel()
        if self.prefetch and self.prefetch is not asyncio.current_task():
            self.prefetch.cancel()
        self.listeners.close()

    def verify(self):
        registry = stereo_registry(self.hass)
        target = self.target
        if isinstance(target, StereoTarget):
            valid = registry.resolve_target(target.pair_id) == target
        else:
            valid = (
                registry.coordinators.get(target.entry.entry_id) is target
                and resolve_stereo(target).status == "unpaired"
            )
        if not self.active or not valid or not all(c.connected for c in self.members):
            self.close()
            raise ValueError("Цель изменилась или недоступна. Для пары выберите общий плеер.")

    async def fill(self):
        # Bound both memory and the number of requests even for a broken/empty cursor.
        for _ in range(3):
            previous = len(self.queue)
            page = await get_zvuk_client(self.hass).get_radio(cursor=self.cursor, **self.options)
            self.verify()
            seen = set(self.recent) | {t["id"] for t in self.queue}
            for track in page["tracks"][:40]:
                tid = str(track.get("id", ""))
                if re.fullmatch("[0-9]{1,20}", tid) and tid not in seen:
                    self.queue.append({**track, "id": tid})
                    seen.add(tid)
            cursor = page.get("cursor")
            if not isinstance(cursor, int) or cursor <= self.cursor:
                break
            self.cursor = cursor
            if len(self.queue) > previous:
                break

    async def _refill(self):
        try:
            await self.fill()
        except Exception as exc:
            _LOGGER.debug("Не удалось пополнить очередь радио (%s)", type(exc).__name__)
        finally:
            self.prefetch = None

    def _track(self):
        source = self.target.source if isinstance(self.target, StereoTarget) else self.target
        return source.track if source else None

    def _delay(self):
        """Seconds to the boundary, recalculated on seek, pause and speed changes."""
        track = self._track()
        if not track or str(track.track_id) != self.current:
            if self.confirmed and track and track.track_id and not track.buffering:
                self.close()
            elif monotonic() >= self.deadline:
                self.close()
            return None if not self.active else 1.0
        self.confirmed = True
        self.deadline = monotonic() + 15
        if (
            self.paused
            or track.buffering
            or not track.playing_known
            or not track.duration_sec
            or track.repeat == "one"
        ):
            return None
        if not track.playing:
            return 0 if (track.position_sec or 0) >= track.duration_sec else None
        source = self.target.source if isinstance(self.target, StereoTarget) else self.target
        pos = track_position(source)
        if pos is None:
            return None
        return max(0, track.duration_sec - pos) / max(0.5, track.playback_speed or 1)

    def observe(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if not self.active:
            return
        try:
            self.verify()
        except ValueError:
            return
        if self.confirmed and any(
            str(getattr(c.track, "media_source", "")).upper() in ("RADIO", "PODCAST", "BLUETOOTH")
            for c in self.members
        ):
            self.close()
            return
        if self.lock.locked():
            return
        if (delay := self._delay()) is not None:
            self.timer = asyncio.get_running_loop().call_later(delay, self._wake, self.current)

    def _wake(self, expected):
        if self.active and expected == self.current and not self.lock.locked():
            if self._delay() == 0:
                self.hass.async_create_task(self._advance(expected))
            else:
                self.observe()

    def transport(self, action):
        self.paused = action == "pause"
        self.observe()

    async def _advance(self, expected):
        try:
            await self.move("next", expected=expected)
        except Exception as exc:
            if self.paused:
                return
            self.close()
            _LOGGER.warning("Радио остановлено при смене трека (%s)", type(exc).__name__)
        finally:
            self.observe()

    async def move(self, action, *, expected=None, selected=None, replace=None):
        async with self.lock:
            self.verify()
            if expected and (expected != self.current or self._delay() != 0):
                return
            before = [getattr(c.track, "track_id", None) for c in self.members]
            if action in ("start", "next") and self.index + 1 >= len(self.queue):
                if self.prefetch:
                    try:
                        await asyncio.shield(self.prefetch)
                    except asyncio.CancelledError:
                        if not self.active and not asyncio.current_task().cancelling():
                            raise ValueError("Радио остановлено.") from None
                        raise
                else:
                    await self.fill()
            if action == "select":
                index = next((i for i, t in enumerate(self.queue) if t["id"] == selected), -1)
            else:
                index = self.index + (-1 if action == "previous" else 1)
            if not 0 <= index < len(self.queue):
                raise ValueError("Нет доступных треков для перехода.")
            user = await self.hass.auth.async_get_user(self.user_id)
            self.verify()
            check_access(self.hass, user, self.target, control=True)
            if before != [getattr(c.track, "track_id", None) for c in self.members]:
                self.close()
                raise ValueError("За время загрузки трек изменился.")
            if expected and self._delay() != 0:
                return
            if self.current and any(t != self.current for t in before):
                raise ValueError("Дождитесь подтверждения трека.")
            item = self.queue[index]
            deeplink = ZvukClient.deeplink_for("track", item["id"])

            def still_current():
                self.verify()
                check_access(self.hass, user, self.target, control=True)
                if before != [getattr(c.track, "track_id", None) for c in self.members] or (
                    expected and self._delay() != 0
                ):
                    raise ValueError("Трек изменился до отправки команды.")

            with validate_before_send(still_current):
                if isinstance(self.target, StereoTarget):
                    if action != "start":
                        replace = replaceable_track_id(self.target.route, self.target.pair_id)
                    # Always request the song itself. An album would supply its own queue.
                    accepted = await self.target.async_play_catalog(deeplink, replace)
                else:
                    accepted = await self.target.async_play_deeplink(deeplink)
            self.verify()
            if not accepted:
                raise ValueError("Колонка отклонила запуск радио.")
            self.paused = False
            self.recent.append(item["id"])
            trim = max(0, index - 12)
            del self.queue[:trim]
            self.index = index - trim
            self.confirmed = False
            self.deadline = monotonic() + 15
            if len(self.queue) - self.index <= 4 and not self.prefetch:
                self.prefetch = self.hass.async_create_task(self._refill())


async def radio_request(hass, target, user, msg):
    action = msg["action"]
    check_access(hass, user, target, control=action != "status")
    waves = hass.data.setdefault(_KEY, {})
    wave = waves.get(_key(target))
    if action == "status" and wave and wave.lock.locked():
        # A device push may arrive before the second member acknowledges the song.
        async with wave.lock:
            wave = waves.get(_key(target))
    if action == "start":
        options = _settings(msg)
        if "replace_track_id" in msg and (
            not isinstance(target, StereoTarget) or not msg["replace_track_id"]
        ):
            raise ValueError("Замена доступна только для стереопары.")
        if wave:
            wave.close()
        wave = waves[_key(target)] = Radio(hass, target, user.id, options)
    if action == "stop" and wave:
        wave.close()
    if not wave or not wave.active:
        if action not in ("stop", "status"):
            raise ValueError("Радио уже остановлено.")
        return {"active": False, "tracks": [], "current_id": None}
    if action != "status":
        try:
            await wave.move(
                action, selected=msg.get("content_id"), replace=msg.get("replace_track_id")
            )
        except BaseException:
            if action == "start":
                wave.close()
            raise
        finally:
            wave.observe()
    return wave.snapshot()


async def radio_skip(coord, pair_id, action):
    """Keep the native next/previous behaviour unless this exact target owns a queue."""
    key = f"pair:{pair_id}" if pair_id else f"entry:{coord.entry.entry_id}"
    wave = coord.hass.data.get(_KEY, {}).get(key)
    if not wave:
        return False
    if coord not in wave.members:
        raise ValueError("Состав плеера изменился.")
    try:
        await wave.move("next" if action == "next" else "previous")
    finally:
        wave.observe()
    return True
