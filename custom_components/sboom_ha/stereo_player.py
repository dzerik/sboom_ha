"""Optional beta controller for an existing, mutually reported native stereo pair.

This entity never creates a pair or a transport. Commands target one member via
its existing coordinator; the shared playback guard remains authoritative.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import SboomCoordinator
from .media_player import SboomMediaPlayer
from .stereo import resolve_stereo

_DATA_KEY = "sboom_ha_stereo_players"


class SboomStereoPlayer(SboomMediaPlayer):
    """One-target view of a confirmed pair; disabled until beta opt-in."""

    _attr_name = "Стереопара (beta)"
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:speaker-multiple"

    def __init__(self, registry: StereoPlayerRegistry, key: tuple[str, str], owner: str) -> None:
        self._registry = registry
        self._stereo_pair_key = key
        self._owner_entry_id = owner
        self._attached = False
        coordinator = registry.coordinators[owner]
        super().__init__(coordinator, coordinator.entry)
        digest = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:24]
        self._attr_unique_id = f"sboom_ha_stereo_{digest}"

    @property
    def coordinator(self) -> SboomCoordinator:
        """Prefer the playing member, otherwise stable native-ID order.

        This selects a command destination, not a native playback leader.
        """
        members = self._registry.members(self._stereo_pair_key)
        for coord in members:
            if coord.track and (coord.track.playing or coord.track.buffering):
                return coord
        return members[0] if members else self._initial_coordinator

    @coordinator.setter
    def coordinator(self, coordinator: SboomCoordinator) -> None:
        self._initial_coordinator = coordinator

    @property
    def available(self) -> bool:
        members = self._registry.members(self._stereo_pair_key)
        return len(members) == 2 and all(coord.connected for coord in members)

    async def async_added_to_hass(self) -> None:
        # The registry already listens to both members, including before this
        # optional entity is enabled. Do not add a third coordinator listener.
        self._attached = True
        self.async_on_remove(self._detach)

    @callback
    def _detach(self) -> None:
        self._attached = False

    async def _run_command(self, coro: Awaitable[None], *, action: str) -> None:
        if not self.available:
            # Inherited controls construct coroutine before dispatch. Close it
            # without executing if topology ceased to be confirmed meanwhile.
            if hasattr(coro, "close"):
                coro.close()
            raise HomeAssistantError("Стереопара недоступна: проверьте обе колонки и состав пары.")
        await super()._run_command(coro, action=action)


class StereoPlayerRegistry:
    """Discover pairs from existing coordinators and own their listeners."""

    def __init__(self) -> None:
        self.coordinators: dict[str, SboomCoordinator] = {}
        self._add_entities: dict[str, AddEntitiesCallback] = {}
        self._unsubscribers: dict[str, Callable[[], None]] = {}
        self._entities: dict[tuple[str, str], SboomStereoPlayer] = {}

    @callback
    def attach(self, coordinator: SboomCoordinator, add_entities: AddEntitiesCallback) -> None:
        entry_id = coordinator.entry.entry_id
        if entry_id in self.coordinators:
            self.detach(entry_id)
        self.coordinators[entry_id] = coordinator
        self._add_entities[entry_id] = add_entities
        self._unsubscribers[entry_id] = coordinator.async_add_listener(self.refresh)
        coordinator.entry.async_on_unload(lambda: self.detach(entry_id))
        self.refresh()

    def members(self, key: tuple[str, str]) -> list[SboomCoordinator]:
        members = []
        for coord in self.coordinators.values():
            info = resolve_stereo(coord)
            if info.status == "confirmed" and info.pair_key == key:
                members.append((info.device_id, coord))
        return [coord for _, coord in sorted(members, key=lambda member: member[0])]

    @callback
    def refresh(self) -> None:
        for coord in tuple(self.coordinators.values()):
            info = resolve_stereo(coord)
            if info.status != "confirmed" or info.pair_key is None:
                continue
            members = self.members(info.pair_key)
            if len(members) != 2 or info.pair_key in self._entities:
                continue
            owner = members[0].entry.entry_id
            entity = SboomStereoPlayer(self, info.pair_key, owner)
            self._entities[info.pair_key] = entity
            self._add_entities[owner]([entity])
        for entity in self._entities.values():
            if entity._attached:
                entity.async_write_ha_state()

    @callback
    def detach(self, entry_id: str) -> None:
        if unsubscribe := self._unsubscribers.pop(entry_id, None):
            unsubscribe()
        self.coordinators.pop(entry_id, None)
        self._add_entities.pop(entry_id, None)
        for key, entity in tuple(self._entities.items()):
            if entity._attached:
                entity.async_write_ha_state()
            if entity._owner_entry_id == entry_id:
                self._entities.pop(key)


@callback
def async_register_stereo_players(
    hass: HomeAssistant,
    coordinator: SboomCoordinator,
    add_entities: AddEntitiesCallback,
) -> None:
    """Attach one entry's existing coordinator to shared pair discovery."""
    registry = hass.data.setdefault(_DATA_KEY, StereoPlayerRegistry())
    registry.attach(coordinator, add_entities)
