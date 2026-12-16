"""Opt-in HA entities for the Zvuk library shared with a physical speaker."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from time import monotonic

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from ._entity_base import SboomEntity
from .const import DOMAIN
from .coordinator import SboomCoordinator
from .stereo import _playback_stale, control_track_id, resolve_stereo
from .stereo_player import StereoTarget, stereo_registry
from .zvuk_catalogue import valid_id
from .zvuk_sharing import shared_counts, subscribe_shared

_NON_MUSIC = {"podcast", "episode", "abook", "audiobook", "book", "chapter", "radio"}


def _music_track(coord: SboomCoordinator) -> str | None:
    track = coord.track
    if (
        not coord.connected
        or coord.stopping
        or not track
        or not track.playing_known
        or track.buffering
        or _playback_stale(coord, monotonic())
        or str(track.provider).lower() != "zvuk"
        # State-format metadata can omit mediaSource, even for known music.
        or (track.media_source is not None and str(track.media_source).upper() != "MUSIC")
        or str(track.playlist_type).lower() in _NON_MUSIC
        or not valid_id(track.track_id)
        or not int(track.track_id)
    ):
        return None
    return str(track.track_id)


def current_zvuk_track_id(coord: SboomCoordinator) -> str | None:
    """Only act on an unambiguous song, including from the SLAVE of a pair."""
    track_id = _music_track(coord)
    if not track_id:
        return None
    info = resolve_stereo(coord)
    if info.status == "unpaired":
        return track_id
    if (
        info.status != "confirmed"
        or not info.pair_key
        or not info.partner
        or _music_track(info.partner) != track_id
    ):
        return None
    target = StereoTarget(info.pair_key, [coord, info.partner])
    return control_track_id(target.route, target.pair_id)


class _SharedLibrary:
    """One subscription and one in-flight snapshot per entry for both platforms."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.counts: dict[str, int] | None = None
        self.pending: list[Callable[[], None]] = []
        self.registered: set[type[ZvukEntity]] = set()
        self.listeners: set[Callable[[], None]] = set()
        self.track_listeners: set[Callable[[], None]] = set()
        self._stop_partner: Callable[[], None] | None = None
        self._stop_topology: Callable[[], None] | None = None
        self._loading = False
        self._dirty = False
        self._closed = False
        self._recheck: asyncio.TimerHandle | None = None
        self._unsubscribe = subscribe_shared(hass, entry.entry_id, self.changed)

    @callback
    def _check_grant(self) -> None:
        """Revalidate the local admin grant without refreshing the cloud snapshot."""
        self._recheck = None
        if not self._closed and not self._loading and not self._dirty:
            self.entry.async_create_background_task(self.hass, self.load(), "sboom_zvuk_grant")

    @callback
    def changed(self) -> None:
        """Invalidate a previous owner's snapshot even while a read is pending."""
        if self._closed or self._dirty:
            return
        self.counts = None
        self._dirty = True
        if not self._loading:
            self.entry.async_create_background_task(self.hass, self.load(), "sboom_zvuk_entities")

    async def load(self) -> None:
        if self._loading or self._closed:
            return
        self._loading = True
        try:
            while True:
                self._dirty = False
                counts = await shared_counts(self.hass, self.entry.entry_id)
                if self._closed:
                    return
                if not self._dirty:
                    break
        finally:
            self._loading = False
        if self._recheck is not None:
            self._recheck.cancel()
            self._recheck = None
        if counts is not None:
            self._recheck = asyncio.get_running_loop().call_later(60, self._check_grant)
            if self.counts == counts:
                return
        self.counts = counts
        if counts is not None:
            for add in self.pending:
                add()
            self.pending.clear()
        self._watch_topology()
        for update in self.listeners | self.track_listeners:
            update()

    @callback
    def listen(self, update: Callable[[], None], needs_track: bool) -> Callable[[], None]:
        listeners = self.track_listeners if needs_track else self.listeners
        listeners.add(update)
        self._watch_topology()

        @callback
        def remove() -> None:
            listeners.discard(update)
            self._watch_topology()

        return remove

    @callback
    def _watch_topology(self) -> None:
        """Only track actions need the other channel's updates."""
        watch = bool(self.track_listeners) and self.counts is not None
        if watch == bool(self._stop_topology):
            return
        if self._stop_topology:
            self._stop_topology()
            self._stop_topology = None
        else:
            self._stop_topology = stereo_registry(self.hass).watch(self._topology_changed)
        self._topology_changed(notify=False)

    @callback
    def _topology_changed(self, *, notify: bool = True) -> None:
        if self._stop_partner:
            self._stop_partner()
            self._stop_partner = None
        if self._stop_topology:
            info = resolve_stereo(self.entry.runtime_data)
            active = stereo_registry(self.hass).coordinators
            if (
                info.status == "confirmed"
                and info.partner
                and active.get(info.partner.entry.entry_id) is info.partner
            ):
                self._stop_partner = info.partner.async_add_listener(self._track_changed)
        if notify:
            self._track_changed()

    @callback
    def _track_changed(self) -> None:
        for update in tuple(self.track_listeners):
            update()

    @callback
    def close(self) -> None:
        self._closed = True
        if self._recheck is not None:
            self._recheck.cancel()
            self._recheck = None
        self.counts = None
        self._unsubscribe()
        self._watch_topology()
        self.listeners.clear()
        self.track_listeners.clear()
        self.pending.clear()


class ZvukEntity(SboomEntity):
    """Only public counts and track actions belong on the shared speaker."""

    @property
    def needs_track(self) -> bool:
        return False

    def __init__(self, library: _SharedLibrary, key: str, icon: str) -> None:
        super().__init__(library.entry.runtime_data, library.entry)
        self._library = library
        self._key = key
        self._attr_icon = icon
        self._attr_translation_key = f"zvuk_{key}"
        self._attr_unique_id = f"{self._device_unique_prefix}_zvuk_{key}"

    @property
    def available(self) -> bool:
        return self._library.counts is not None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._library.listen(self.async_write_ha_state, self.needs_track))


async def async_setup_zvuk(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    entity_type: type[ZvukEntity],
    icons: dict[str, str],
) -> None:
    """Only register entities after sharing is enabled, including at runtime."""
    key = f"{DOMAIN}_zvuk_entities_{entry.entry_id}"
    library = hass.data.get(key)
    if library is None:
        hass.data[key] = library = _SharedLibrary(hass, entry)

        @callback
        def unload() -> None:
            library.close()
            hass.data.pop(key, None)

        entry.async_on_unload(unload)
        await library.load()

    if entity_type in library.registered or library._closed:
        return
    library.registered.add(entity_type)

    def add() -> None:
        async_add_entities([entity_type(library, name, icon) for name, icon in icons.items()])

    if library.counts is None:
        library.pending.append(add)
    else:
        add()
