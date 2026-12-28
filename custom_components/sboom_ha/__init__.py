"""SBoom (LAN) — Home Assistant custom integration for SberBoom-class speakers."""
from __future__ import annotations

import logging
from functools import partial
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from .const import (
    DOMAIN,
    ZVUK_CLIENT_KEY,
)
from .coordinator import SboomCoordinator
from .helpers import sber_device_id
from .sberstack_notice import async_watch_sberstack_ui
from .services import async_register_services
from .websocket_api import async_setup_websocket_api

_LOGGER = logging.getLogger(__name__)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Координатор живёт в entry.runtime_data (IQS bronze runtime-data),
# а не в hass.data[DOMAIN].
SboomConfigEntry = ConfigEntry  # alias для читаемости сигнатур

PLATFORMS: list[Platform] = [
    Platform.MEDIA_PLAYER,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.CAMERA,
    Platform.DEVICE_TRACKER,
    Platform.CALENDAR,
]


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Регистрация сервисов на старте HA (IQS bronze action-setup).

    Сервисы должны существовать даже когда ни один entry не загружен —
    тогда автоматизации с ними валидируются и падают с внятной ошибкой
    (ServiceValidationError), а не с «service not found».
    """
    async_register_services(hass)
    async_setup_websocket_api(hass)
    from homeassistant.helpers.dispatcher import async_dispatcher_connect

    from .player_tools import get_tools
    from .radio import close_radio, detach_personal, play_personal

    hass.data["sboom_ha.play_personal"] = partial(play_personal, hass)

    async def _account_changed(owner: str) -> None:
        await detach_personal(hass, owner)

    disconnect = async_dispatcher_connect(hass, "zvuk_account_changed", _account_changed)
    tools = get_tools(hass)
    await tools.load()

    async def _close_zvuk(_event: Any) -> None:
        disconnect()
        hass.data.pop("sboom_ha.play_personal", None)
        close_radio(hass)
        tools.close()
        await _async_close_zvuk_client(hass)

    # Кешированный ZvukClient держит пул httpx-соединений — закрываем при
    # остановке HA (аудит #31; раньше aclose() был мёртвым кодом).
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _close_zvuk)
    async_watch_sberstack_ui(hass, DOMAIN)
    return True


async def _async_close_zvuk_client(hass: HomeAssistant) -> None:
    """Закрыть разделяемый ZvukClient (если создавался)."""
    client = hass.data.pop(ZVUK_CLIENT_KEY, None)
    if client is not None:
        await client.aclose()


async def async_setup_entry(hass: HomeAssistant, entry: SboomConfigEntry) -> bool:
    """Поднимаем coordinator + форвардим платформы."""
    coordinator = SboomCoordinator(hass, entry)
    await coordinator.async_start()

    entry.runtime_data = coordinator

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        # Иначе утекли бы supervisor-task и открытый WS: HA повторит setup,
        # а старый координатор продолжил бы жить без владельца.
        await coordinator.async_stop()
        raise
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SboomConfigEntry) -> bool:
    """Очистка при удалении.

    Порядок стандартный для HA: сначала выгружаем платформы (их entities ещё
    могут обращаться к координатору), и только при успехе гасим координатор.
    Иначе неудачная выгрузка платформ оставила бы entry в состоянии loaded
    с уже остановленным координатором.
    """
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coordinator: SboomCoordinator | None = getattr(entry, "runtime_data", None)
        if coordinator is not None:
            await coordinator.async_stop()
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Полное удаление entry: чистим персистентный lyrics-кеш из .storage.

    Без этого файлы sboom_ha_lyrics_<entry_id> оставались бы сиротами.
    """
    from homeassistant.helpers.storage import Store

    from .lyrics_manager import LYRICS_STORE_VERSION
    store = Store(hass, LYRICS_STORE_VERSION, f"{DOMAIN}_lyrics_{entry.entry_id}")
    await store.async_remove()


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Разрешить удаление старого устройства, сохранив актуальное даже офлайн."""
    current_id = sber_device_id(entry)
    identifiers = {
        identifier
        for domain, identifier in device_entry.identifiers
        if domain == DOMAIN
    }
    return bool(current_id and identifiers and current_id not in identifiers)


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Миграция config entry между MAJOR.MINOR версиями.

    Сейчас актуальная версия: VERSION=1, MINOR_VERSION=1 — миграции не требуются.
    При появлении изменения формата (data → options перенос или добавление полей)
    добавлять блоки `if version == 1: data = {...}; entry.minor_version = 2`.
    """
    _LOGGER.debug(
        "migrating config entry from version %s.%s",
        entry.version,
        entry.minor_version,
    )
    # Будущие миграции — здесь.
    return True
