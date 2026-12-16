"""HA-facing Zvuk entities. No account, storage, network or real speakers."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.exceptions import HomeAssistantError
from sboom_ha import button, music_account, sensor, zvuk_entities, zvuk_sharing
from sboom_ha.stereo_player import stereo_registry
from sboom_ha.zvuk_entities import ZvukEntity, current_zvuk_track_id

from tests._fakes import build_coordinator, make_entry, make_track
from tests.test_stereo_entities import notify, pair


@pytest.fixture
def shared(monkeypatch):
    read = AsyncMock(return_value=None)
    monkeypatch.setattr(zvuk_entities, "shared_counts", read)
    monkeypatch.setattr(button, "press_shared", AsyncMock())
    return read


class Platform:
    """Keep the minimal HA stubs' lifecycle callbacks and entity writes observable."""

    def __init__(self, coord):
        self.coord = coord
        self.hass = coord.hass
        self.entry = coord.entry
        self.tasks = []
        self.unload = []
        self.added = []
        self.entry.async_on_unload = self.unload.append
        self.entry.async_create_background_task = self.create_task

    def create_task(self, hass, coro, name):
        self.tasks.append(asyncio.create_task(coro))
        return self.tasks[-1]

    async def setup(self):
        for module in (sensor, button):
            await module.async_setup_entry(self.hass, self.entry, self.added.extend)

    @property
    def entities(self):
        return {
            e._attr_translation_key.removeprefix("zvuk_"): e
            for e in self.added
            if isinstance(e, ZvukEntity)
        }

    async def update(self):
        zvuk_sharing.notify_shared(self.hass, self.entry.entry_id)
        await asyncio.gather(*self.tasks)

    async def attach(self, key):
        entity = self.entities[key]
        entity.async_write_ha_state = Mock()
        remove = []
        entity.async_on_remove = remove.append
        await entity.async_added_to_hass()
        return entity, remove.pop()


async def test_dynamic_opt_in_and_revoke_do_not_duplicate_or_leak_data(shared):
    platform = Platform(build_coordinator())
    await platform.setup()
    baseline = len(platform.added)
    assert not platform.entities
    shared.assert_awaited_once_with(platform.hass, platform.entry.entry_id)
    shared.return_value = {"tracks": 7, "releases": 0, "artists": 2}
    await platform.update()
    assert len(platform.added) == baseline + 9
    entities = platform.entities
    assert set(entities) == {
        "tracks",
        "artists",
        "releases",
        "playlists",
        "favorite",
        "unfavorite",
        "hide",
        "unhide",
        "refresh",
    }
    assert entities["tracks"].native_value == 7
    assert entities["artists"].native_value == 2
    assert entities["releases"].native_value == 0
    assert entities["playlists"].native_value is None
    assert entities["playlists"].available
    assert not entities["favorite"].available
    assert entities["refresh"].available
    for key, entity in entities.items():
        assert entity._attr_unique_id == f"sboom_ha_test-device-id_zvuk_{key}"
        assert ("sboom_ha", "test-device-id") in entity._attr_device_info.identifiers
        assert not getattr(entity, "extra_state_attributes", None)
    tracks, detach = await platform.attach("tracks")
    shared.return_value = None
    await platform.update()
    tracks.async_write_ha_state.assert_called_once_with()
    assert all(not e.available for e in entities.values())
    assert tracks.native_value is None
    with pytest.raises(HomeAssistantError):
        await entities["refresh"].async_press()
    button.press_shared.assert_not_awaited()
    detach()
    shared.return_value = {"playlists": 4}
    await platform.update()
    assert len(platform.added) == baseline + 9
    assert platform.entities == entities
    assert entities["playlists"].native_value == 4
    assert tracks.native_value is None
    tracks.async_write_ha_state.assert_called_once_with()
    platform.unload.pop()()
    assert all(not e.available for e in entities.values())
    await platform.update()
    assert shared.await_count == 4


async def test_initially_shared_buttons_use_track_at_press_time_and_only_that_speaker(shared):
    coord = build_coordinator(track=make_track())
    coord._set_connected(True)
    first = Platform(coord)
    other = Platform(
        build_coordinator(
            hass=coord.hass,
            entry=make_entry(
                entry_id="other",
                device_id="other-speaker",
            ),
        )
    )
    shared.return_value = {}
    await first.setup()
    shared.return_value = None
    await other.setup()
    assert not other.entities
    assert len(first.entities) == 9
    coord.track = make_track(track_id="5000", playing=False)
    for key in ("favorite", "unfavorite", "hide", "unhide"):
        entity = first.entities[key]
        assert entity.available
        assert not entity._attr_entity_registry_visible_default
        await entity.async_press()
        button.press_shared.assert_awaited_with(first.hass, first.entry.entry_id, key, "5000")
    coord.track = None
    assert not first.entities["hide"].available
    with pytest.raises(HomeAssistantError):
        await first.entities["hide"].async_press()
    assert button.press_shared.await_count == 4
    await first.entities["refresh"].async_press()
    button.press_shared.assert_awaited_with(first.hass, first.entry.entry_id, "refresh", None)
    button.press_shared.side_effect = HomeAssistantError("denied")
    with pytest.raises(HomeAssistantError, match="denied"):
        await first.entities["refresh"].async_press()


async def test_concurrent_platform_setup_reads_only_one_shared_snapshot(shared):
    p = Platform(build_coordinator())
    started = asyncio.Event()
    release = asyncio.Event()

    async def read(*args):
        started.set()
        await release.wait()
        return {"tracks": 3}

    shared.side_effect = read
    first = asyncio.create_task(button.async_setup_entry(p.hass, p.entry, p.added.extend))
    await asyncio.wait_for(started.wait(), 1)
    await sensor.async_setup_entry(p.hass, p.entry, p.added.extend)
    assert not p.entities
    release.set()
    await first
    shared.assert_awaited_once()
    assert len(p.entities) == 9
    assert p.entities["tracks"].native_value == 3


async def test_live_grant_exposes_only_numeric_counts_and_fails_closed(monkeypatch):
    p = Platform(build_coordinator())
    user = SimpleNamespace(id="owner", is_admin=True, is_active=True)
    p.hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=user))
    counts = {"tracks": "private name", "artists": True, "releases": -3, "playlists": 4}
    account = SimpleNamespace(binding=AsyncMock(return_value=("owner", "revision", counts)))
    monkeypatch.setattr(music_account, "get_accounts", lambda hass: account)
    await p.setup()
    for key in ("tracks", "artists", "releases"):
        assert p.entities[key].native_value is None
    assert p.entities["playlists"].native_value == 4
    user.is_admin = False
    await p.update()
    assert p.entities["playlists"].native_value is None
    assert not any(e.available for e in p.entities.values())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("track_id", None),
        ("track_id", "0"),
        ("track_id", "1234.5"),
        ("track_id", "９"),
        ("track_id", "9" * 21),
        ("track_id", "other:123"),
        ("media_source", "BLUETOOTH"),
        ("media_source", "RADIO"),
        ("media_source", "PODCAST"),
        ("media_source", "unknown"),
        ("provider", None),
        ("provider", "other"),
        ("playlist_type", "podcast"),
        ("playlist_type", "abook"),
        ("buffering", True),
        ("playing_known", False),
    ],
)
def test_current_track_rejects_ambiguous_metadata(field, value):
    coord = build_coordinator(track=make_track())
    coord._set_connected(True)
    coord.track.media_source = "MUSIC"
    assert current_zvuk_track_id(coord) == "1001"
    setattr(coord.track, field, value)
    assert current_zvuk_track_id(coord) is None


def test_current_track_requires_live_speaker_and_fresh_track():
    coord = build_coordinator(track=make_track())
    assert current_zvuk_track_id(coord) is None
    coord._set_connected(True)
    assert current_zvuk_track_id(coord) == "1001"
    coord.playback_updated_at = monotonic() - 300
    assert current_zvuk_track_id(coord) is None


async def test_both_channels_require_agreement_and_follow_partner_events(shared):
    hass, left, right = pair()
    left.state.device.multiroom_mode = "MASTER"
    right.state.device.multiroom_mode = "SLAVE"
    registry = stereo_registry(hass)
    for member in (left, right):
        member.track = make_track()
        registry.attach(member, lambda _entities: None)
    assert current_zvuk_track_id(left) == current_zvuk_track_id(right) == "1001"
    platform = Platform(right)
    shared.return_value = {}
    await platform.setup()
    tracks, _ = await platform.attach("tracks")
    refresh, _ = await platform.attach("refresh")
    assert len(left.listeners) == 1
    favorite, _ = await platform.attach("favorite")
    hide, detach_hide = await platform.attach("hide")
    assert len(left.listeners) == 2  # registry + one subscription for all track actions
    assert favorite.available
    await favorite.async_press()
    button.press_shared.assert_awaited_once_with(hass, right.entry.entry_id, "favorite", "1001")
    left.track = make_track(track_id="9000")
    notify(left)
    favorite.async_write_ha_state.assert_called_once()
    hide.async_write_ha_state.assert_called_once()
    refresh.async_write_ha_state.assert_not_called()
    tracks.async_write_ha_state.assert_not_called()
    detach_hide()
    assert not favorite.available
    left.track = make_track(provider="other")
    assert current_zvuk_track_id(right) is None
    left.track = make_track()
    left.state.device.multiroom_mode = "SLAVE"
    assert current_zvuk_track_id(right) is None
    shared.return_value = None
    await platform.update()
    assert len(left.listeners) == 1
    shared.return_value = {}
    await platform.update()
    assert len(left.listeners) == 2
    registry.detach(left.entry.entry_id)
    assert not left.listeners
    platform.unload.pop()()
    registry.detach(right.entry.entry_id)
    assert not right.listeners


async def test_revocation_during_read_discards_old_result_and_unload_cancels_registration(shared):
    platform = Platform(build_coordinator())
    await platform.setup()
    pending = asyncio.Event()
    release = asyncio.Event()

    async def slow_read(*args):
        pending.set()
        await release.wait()
        shared.side_effect = None
        return {"tracks": 999}

    for unload in (False, True):
        pending.clear()
        release.clear()
        shared.side_effect = slow_read
        task = asyncio.create_task(platform.update())
        await asyncio.wait_for(pending.wait(), 1)
        if unload:
            platform.unload.pop()()
        else:
            zvuk_sharing.notify_shared(platform.hass, platform.entry.entry_id)
        release.set()
        await task
        assert not platform.entities


def test_translation_keys_available_in_both_languages():
    root = Path(button.__file__).parent
    for path in (
        root / "strings.json",
        root / "translations/en.json",
        root / "translations/ru.json",
    ):
        resource = json.loads(path.read_text(encoding="utf-8"))
        for module, keys in (("button", button._ZVUK_BUTTONS), ("sensor", sensor._ZVUK_COUNTS)):
            for key in keys:
                assert resource["entity"][module][f"zvuk_{key}"]["name"]
        assert resource["exceptions"]["zvuk_action_unavailable"]["message"]


async def test_admin_revocation_checked_while_shared_without_cloud_requests(shared):
    shared.return_value = {"tracks": 7}
    platform = Platform(build_coordinator())
    await platform.setup()
    tracks = platform.entities["tracks"]
    timer = tracks._library._recheck
    assert timer is not None
    shared.return_value = None
    timer.cancel()
    tracks._library._check_grant()
    await asyncio.gather(*platform.tasks)
    assert not tracks.available and tracks._library._recheck is None
    shared.return_value = {"tracks": 8}
    await platform.update()
    timer = tracks._library._recheck
    platform.unload.pop()()
    assert timer.cancelled()
