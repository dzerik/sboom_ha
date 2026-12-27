"""One volatile playback queue per speaker or verified stereo pair."""

from __future__ import annotations

import asyncio
import logging
import re
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import ExitStack, contextmanager
from time import monotonic
from typing import Any
from uuid import uuid4

from homeassistant.core import HomeAssistant
from salute_client.sboom import validate_before_send
from zvuk_client import ZvukClient
from zvuk_client.zvuk_catalogue import valid_id

from . import _playback_queue as playback
from ._ha_helpers import get_zvuk_client
from .const import DOMAIN
from .coordinator import SboomCoordinator
from .helpers import cover_url, track_position
from .play_trace import trace_play
from .player_tools import player_entity
from .stereo import control_track_id, replaceable_track_id, resolve_stereo
from .stereo_player import StereoTarget, stereo_registry

_LOGGER = logging.getLogger(__name__)
_KEY = f"{DOMAIN}.radio"
_TITLES = {
    "wave": "Автоподбор по настроению",
    "track": "Автоподбор по треку",
    "artist": "Автоподбор по артисту",
}
_MAX_FUTURE = 150
Target = SboomCoordinator | StereoTarget
PersonalFlow = Callable[[], Awaitable[dict[str, Any]]]


class AccountError(Exception):
    """The selected user's optional Zvuk profile is no longer available."""


def _key(target: Target) -> str:
    return (
        f"pair:{target.pair_id}"
        if isinstance(target, StereoTarget)
        else f"entry:{target.entry.entry_id}"
    )


def check_access(hass, user, target: Target, *, control: bool, queue: bool = True) -> None:
    """Changing music or navigating a personal queue additionally requires its owner."""
    player = player_entity(hass, target)
    if not user or not getattr(user, "is_active", True) or not player:
        raise PermissionError
    if not user.permissions.check_entity(player.entity_id, "read"):
        raise PermissionError
    if control and not user.permissions.check_entity(player.entity_id, "control"):
        raise PermissionError
    if control and queue and (wave := affected_radio(hass, target)):
        wave.check_owner(user)


async def detach_personal(hass: HomeAssistant, owner: str) -> None:
    """Forget this owner's stream on all targets, keeping current playback intact."""
    for wave in list(hass.data.get(_KEY, {}).values()):
        if wave.personal_flow is not None and wave.user_id == owner:
            wave.close()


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
        raise ValueError("Выберите трек или артиста для автоподбора.")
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

    def __init__(
        self,
        hass,
        target: Target,
        user_id: str,
        options: dict,
        personal_flow: PersonalFlow | None = None,
    ):
        self.hass = hass
        self.target = target
        self.members = target.members if isinstance(target, StereoTarget) else [target]
        self.user_id = user_id
        self.options = options
        self.personal_flow = personal_flow
        self.list_title: str | None = None
        self.verify_personal: Callable[[], Awaitable[None]] | None = None
        self.autofill = options["kind"] != "queue"
        self.revision = uuid4().hex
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
            "current_index": self.index,
            "revision": self.revision,
            "autofill": self.autofill,
            "tracks": list(self.queue),
            "title": _TITLES.get(
                self.options["kind"],
                self.list_title or ("Мой поток" if self.personal_flow else "Очередь HA"),
            ),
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

    def check_owner(self, user) -> None:
        if self.personal_flow is not None and (not user or user.id != self.user_id):
            raise PermissionError

    def _check_revision(self, revision: str | None, *, required: bool = True) -> None:
        try:
            playback.check_revision(self.revision, revision, required=required)
        except playback.RevisionConflict as exc:
            raise ValueError("Очередь изменилась. Обновите список и повторите действие.") from exc

    def _find(self, content: str | None) -> int:
        return next((i for i, t in enumerate(self.queue) if t["id"] == content), -1)

    def _anchor(self):
        """Return one confirmed source and song. Never replace ambiguous native playback."""
        if all(member.track is None for member in self.members):
            return None, None
        target = self.target
        if isinstance(target, StereoTarget):
            source = target.source
            tid = control_track_id(target.route, target.pair_id)
        else:
            source = target
            tid = source.track.track_id
        if (
            not source
            or not valid_id(tid)
            or any(
                t is None
                or t.buffering
                or not t.playing_known
                or not t.duration_sec
                or str(t.media_source or "").upper() in ("RADIO", "PODCAST", "BLUETOOTH")
                for t in (member.track for member in self.members)
            )
        ):
            raise ValueError("Дождитесь подтверждения текущего трека на плеере.")
        return source, str(tid)

    async def _enqueue(self, user, msg) -> None:
        content = msg.get("content_id")
        if not valid_id(content) or msg.get("position") not in ("next", "end"):
            raise ValueError("Выберите трек и место в очереди.")
        content = str(content)
        source, playing = self._anchor()
        if self.current and self.current != playing:
            raise ValueError("Текущий трек изменился.")
        if playing == content:
            raise ValueError("Этот трек уже играет.")
        index = self._find(content)
        if index <= self.index and len(self.queue) - self.index - 1 >= _MAX_FUTURE:
            raise ValueError("Очередь заполнена. Удалите один из треков.")
        if index < 0:
            tracks = await get_zvuk_client(self.hass).get_tracks([content])
            self.verify()
            check_access(self.hass, user, self.target, control=True)
            self._check_revision(msg.get("revision"), required=False)
            if (source, playing) != self._anchor():
                raise ValueError("За время загрузки трек или источник изменился.")
            if not tracks or str(tracks[0].get("id")) != content:
                raise ValueError("Трек недоступен в каталоге Zvuk.")
            item = {**tracks[0], "id": content}
            # A background page may have supplied this same song during the lookup.
            index = self._find(content)
        else:
            item = self.queue[index]
        if self.current is None and playing:
            track = source.track
            self.queue.append(
                {
                    "id": playing,
                    "title": track.title,
                    "artists": track.artists,
                    "cover_url": cover_url(track),
                    "duration": track.duration_sec,
                }
            )
            self.index = 0
            self.recent.append(playing)
            self.confirmed = True
        # One entry per id keeps select unambiguous. Adding it again repositions it.
        if index >= 0:
            self.queue.pop(index)
            if index < self.index:
                self.index -= 1
        self.queue.insert(self.index + 1 if msg["position"] == "next" else len(self.queue), item)

    async def edit(self, user, msg):
        """An idle speaker starts the first item before releasing the queue lock."""
        async with self.lock:
            self.verify()
            check_access(self.hass, user, self.target, control=True)
            action = msg["action"]
            self._check_revision(msg.get("revision"), required=action != "enqueue")
            if self.current and any(
                getattr(c.track, "track_id", None) != self.current for c in self.members
            ):
                raise ValueError("Дождитесь подтверждения трека.")
            if action == "enqueue":
                await self._enqueue(user, msg)
                if self.current is None:
                    return await self._play_locked("start")
            elif action == "clear":
                self.autofill = False
                if self.prefetch:
                    self.prefetch.cancel()
                del self.queue[self.index + 1 :]
            else:
                index = self._find(msg.get("content_id"))
                if index <= self.index:
                    raise ValueError("Выберите трек из следующих в очереди.")
                if action not in ("move", "remove"):
                    raise ValueError("Неизвестное действие с очередью.")
                dest = msg.get("to_index") if action == "move" else None
                if action == "move" and dest is None:
                    raise ValueError("Выберите позицию после текущего трека.")
                try:
                    order = playback.future_order(len(self.queue), self.index, index, dest)
                except ValueError as exc:
                    raise ValueError("Выберите позицию после текущего трека.") from exc
                if action == "remove":
                    self.recent.append(self.queue[index]["id"])
                self.queue[:] = [self.queue[i] for i in order]
            self.revision = uuid4().hex

    async def fill(self):
        # Bound both memory and the number of requests even for a broken/empty cursor.
        for _ in range(3):
            if self.personal_flow is not None:
                user = await self.hass.auth.async_get_user(self.user_id)
                self.verify()
                check_access(self.hass, user, self.target, control=True)
                if not self.autofill:
                    return
                try:
                    page = await self.personal_flow()
                except AccountError:
                    self.close()
                    raise
                except Exception:
                    # Do not expose exceptions from an authenticated HTTP client.
                    raise ValueError("Не удалось загрузить личный поток Zvuk.") from None
            else:
                page = await get_zvuk_client(self.hass).get_radio(
                    cursor=self.cursor, **self.options
                )
            self.verify()
            if not self.autofill:
                return
            previous = len(self.queue)
            # Keep deliberate repeats in an ordered list. Only radio recommendations
            # need deduplication against recently played songs.
            if self.verify_personal and page.get("source") in {"favorites", "selection"}:
                self.list_title = "Избранное" if page["source"] == "favorites" else "Подборка Zvuk"
            seen = set(self.recent) | {t["id"] for t in self.queue}
            for track in page["tracks"][:40]:
                if len(self.queue) - self.index - 1 >= _MAX_FUTURE:
                    break
                tid = str(track.get("id", ""))
                if valid_id(tid) and (self.list_title or tid not in seen):
                    self.queue.append({**track, "id": tid})
                    seen.add(tid)
            if len(self.queue) > previous:
                self.revision = uuid4().hex
            if self.list_title and page.get("last"):
                self.autofill = False
                break
            if self.personal_flow is None:
                cursor = page.get("cursor")
                if not isinstance(cursor, int) or cursor <= self.cursor:
                    break
                self.cursor = cursor
            if len(self.queue) > previous or not page["tracks"]:
                break

    async def _refill(self):
        try:
            await self.fill()
        except PermissionError:
            self.close()
        except Exception as exc:
            _LOGGER.debug("Не удалось пополнить очередь (%s)", type(exc).__name__)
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
        if self.paused or track.buffering or not track.playing_known or not track.duration_sec:
            return None
        source = self.target.source if isinstance(self.target, StereoTarget) else self.target
        return playback.radio_delay(
            track_position(source) if track.playing else track.position_sec,
            track.duration_sec,
            playing=track.playing,
            speed=track.playback_speed or 1,
            repeat_one=track.repeat == "one",
        )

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
            _LOGGER.warning("Автоподбор остановлен при смене трека (%s)", type(exc).__name__)
        finally:
            self.observe()

    async def move(self, action, **options):
        async with self.lock:
            await self._play_locked(action, **options)

    async def _play_locked(
        self, action, *, expected=None, selected=None, replace=None, revision=None
    ):
        self.verify()
        self._check_revision(
            revision,
            required=action == "select" and self.options["kind"] in ("queue", "personal"),
        )
        if expected and (expected != self.current or self._delay() != 0):
            return
        before = [getattr(c.track, "track_id", None) for c in self.members]
        if action in ("start", "next") and self.index + 1 >= len(self.queue):
            if not self.autofill:
                if expected:
                    self.close()
                    return
                raise ValueError("В очереди больше нет треков.")
            if self.prefetch:
                try:
                    await asyncio.shield(self.prefetch)
                except asyncio.CancelledError:
                    if not self.active and not asyncio.current_task().cancelling():
                        raise ValueError("Очередь уже остановлена.") from None
                    raise
            else:
                await self.fill()
        if action == "select":
            index = self._find(selected)
        else:
            index = self.index + (-1 if action == "previous" else 1)
        if not 0 <= index < len(self.queue):
            raise ValueError("Нет доступных треков для перехода.")
        if self.verify_personal:
            try:
                await self.verify_personal()
            except Exception:
                self.close()
                raise AccountError("not_connected") from None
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

        with trace_play(self.hass, self.user_id, self.target, deeplink, operation="sboom/radio") as span, validate_before_send(still_current):
            if isinstance(self.target, StereoTarget):
                if action != "start":
                    replace = replaceable_track_id(self.target.route, self.target.pair_id)
                # Always request the song itself. An album would supply its own queue.
                accepted = await self.target.async_play_catalog(deeplink, replace)
            else:
                accepted = await self.target.async_play_deeplink(deeplink)
            span["accepted"] = accepted
        self.verify()
        if not accepted:
            raise ValueError("Колонка отклонила запуск трека.")
        self.paused = False
        self.recent.append(item["id"])
        trim = max(0, index - 12)
        del self.queue[:trim]
        self.index = index - trim
        self.revision = uuid4().hex
        self.confirmed = False
        self.deadline = monotonic() + 15
        if self.autofill and len(self.queue) - self.index <= 4 and not self.prefetch:
            self.prefetch = self.hass.async_create_task(self._refill())


async def play_personal(hass, player: str, user, flow: PersonalFlow, verify) -> None:
    """Launch a Zvuk-owned feed on exactly one registered speaker or stereo pair."""
    registry = stereo_registry(hass)
    targets = [
        target
        for target in (*registry.coordinators.values(), *registry.targets())
        if (entity := player_entity(hass, target)) and entity.entity_id == player
    ]
    if len(targets) != 1:
        raise ValueError("Выберите доступную Сберколонку или стереопару.")
    await radio_request(
        hass, targets[0], user, {"action": "personal"}, personal_flow=flow, verify_personal=verify
    )


async def radio_request(
    hass, target, user, msg, *, personal_flow: PersonalFlow | None = None, verify_personal=None
):
    action = msg["action"]
    check_access(hass, user, target, control=action != "status")
    waves = hass.data.setdefault(_KEY, {})
    wave = waves.get(_key(target))
    if wave:
        wave.check_owner(user)
    if action == "status" and wave and wave.lock.locked():
        # A device push may arrive before the second member acknowledges the song.
        async with wave.lock:
            wave = waves.get(_key(target))
            check_access(hass, user, target, control=False)
            if wave:
                wave.check_owner(user)
    starting = action in ("start", "personal")
    creating = starting or (action == "enqueue" and not wave)
    if starting:
        if action == "personal" and not callable(personal_flow):
            raise ValueError("Подключите личный аккаунт Zvuk.")
        options = _settings(msg) if action == "start" else {"kind": "personal"}
        if "replace_track_id" in msg and (
            not isinstance(target, StereoTarget) or not msg["replace_track_id"]
        ):
            raise ValueError("Замена доступна только для стереопары.")
        if wave:
            wave.close()
        wave = waves[_key(target)] = Radio(
            hass, target, user.id, options, personal_flow if action == "personal" else None
        )
        wave.verify_personal = verify_personal
    elif creating:
        wave = waves[_key(target)] = Radio(hass, target, user.id, {"kind": "queue"})
    if action == "stop" and wave:
        wave.close()
    if not wave or not wave.active:
        if action not in ("stop", "status"):
            raise ValueError("Очередь уже остановлена.")
        return {"active": False, "tracks": [], "current_id": None}
    if action != "status":
        try:
            if action in ("enqueue", "move", "remove", "clear"):
                await wave.edit(user, msg)
            elif starting or action in ("next", "previous", "select"):
                await wave.move(
                    "start" if starting else action,
                    selected=msg.get("content_id"),
                    replace=msg.get("replace_track_id"),
                    revision=msg.get("revision"),
                )
            else:
                raise ValueError("Неизвестное действие с очередью.")
        except BaseException:
            if creating:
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
