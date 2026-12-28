"""Tools shared by the SBoom card and panel."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sboom_ha import websocket_api as ws

from tests.test_stereo_targets import PAIR_ID, connection, live  # noqa: F401

FAV = {"kind": "track", "id": "42", "title": "Песня", "subtitle": "Группа", "pinned": True}


@pytest.fixture
def player(live, monkeypatch):  # noqa: F811
    hass, left, right, _ = live
    monkeypatch.setattr("sboom_ha.player_tools.Context", SimpleNamespace)
    client = connection()
    client.user = MagicMock(id="one")
    client.user.permissions.check_entity.return_value = True
    hass.data["entity_registry"] = {
        "pair": [
            SimpleNamespace(
                config_entry_id=left.entry.entry_id,
                unique_id="sboom_ha_stereo_" + PAIR_ID,
                entity_id="media_player.pair",
                device_id="pair_device",
            )
        ]
    }
    return hass, left, right, client


async def call(player, **params):
    hass, _, _, client = player
    client.reset_mock()
    await ws.ws_tools(hass, client, {"id": 8, "pair_id": PAIR_ID, **params})
    client.send_error.assert_not_called()
    return client.send_result.call_args.args[1]


async def test_user_library_and_profiles(player):
    _hass, left, _right, client = player
    left.device_state.timers = [{"id": "t", "timeLeftSec": 72, "intervalSec": 90}]
    snap = await call(player, favorite=FAV)
    assert snap["favorites"] == [FAV]
    assert snap["device_id"] == "pair_device"
    assert snap["schedule"][0]["kind"] == "timer"
    assert snap["schedule"][0]["entry_id"] == left.entry.entry_id
    assert len(snap["speakers"]) == 2
    assert snap["connected"]
    updated = dict(FAV, pinned=False)
    assert (await call(player, favorite=updated))["favorites"] == [updated]
    levels = {"day": 30, "night": 0, "kids": 20}
    assert (await call(player, profiles=levels))["profiles"] == levels
    client.user.id = "two"
    snap = await call(player)
    assert not snap["favorites"]
    assert snap["profiles"] != levels
    client.user.id = "one"
    assert (await call(player, remove={"id": "42", "kind": "track"}))["favorites"] == []


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"entry_id": ""},
        {"pair_id": PAIR_ID, "entry_id": "abc"},
        {"pair_id": PAIR_ID, "minutes": -1},
        {"pair_id": PAIR_ID, "minutes": 30, "favorite": FAV},
        {"pair_id": PAIR_ID, "favorite": dict(FAV, id="1&pid=2")},
        {"pair_id": PAIR_ID, "profiles": {"day": 1, "night": 0, "kids": True}},
    ],
)
async def test_invalid_args(player, args):
    hass, _, _, client = player
    await ws.ws_tools(hass, client, {"id": 1, **args})
    client.send_error.assert_called_once()
    client.send_result.assert_not_called()


async def test_timer_cancel_and_expiry(player):
    from sboom_ha.player_tools import get_tools

    hass, _, _, _ = player
    tools = get_tools(hass)
    hass.services.async_call = AsyncMock()
    assert (await call(player, minutes=15))["sleep_until"]
    key, old = next(iter(tools.timers.items()))
    await call(player, minutes=30)
    await tools.expire(key, old)
    hass.services.async_call.assert_not_called()
    assert (await call(player, minutes=0))["sleep_until"] is None
    assert not tools.timers
    await call(player, minutes=60)
    await tools.expire(key, tools.timers[key])
    hass.services.async_call.assert_awaited_once()
    assert hass.services.async_call.call_args.args[:3] == (
        "media_player",
        "media_pause",
        {"entity_id": "media_player.pair"},
    )
    assert not tools.timers


async def test_permission_and_target_change(player):
    from sboom_ha.player_tools import get_tools

    hass, _left, right, client = player
    hass.services.async_call = AsyncMock()
    client.user.permissions.check_entity.return_value = False
    await ws.ws_tools(hass, client, {"id": 2, "pair_id": PAIR_ID, "minutes": 15})
    client.send_error.assert_called_once()
    client.user.permissions.check_entity.return_value = True
    await call(player, minutes=15)
    tools = get_tools(hass)
    right.device_state.stereo_pair_device = None
    await tools.expire(*next(iter(tools.timers.items())))
    hass.services.async_call.assert_not_called()


async def test_restart_and_reading_schedule_does_not_extend_timer(player):
    from datetime import UTC, datetime, timedelta

    from sboom_ha.player_tools import PlayerTools, get_tools, schedule

    hass, left, _, _ = player
    before = datetime.now(UTC)
    left.device_state.timers = [{"timeLeftSec": 60}, {"timeLeftSec": float("nan")}]
    left.timers_observed_at = before
    assert schedule([left], before) == schedule([left], before + timedelta(seconds=30))
    assert not schedule([left], before + timedelta(minutes=1, seconds=1))
    first = await call(player, minutes=15)
    tools = get_tools(hass)
    tools.close()
    after = PlayerTools(hass)
    after.store = tools.store
    await after.load()
    try:
        assert len(after.timers) == 1
        assert next(iter(after.timers.values())).until.isoformat() == first["sleep_until"]
    finally:
        after.close()


async def test_persistence_failure_preserves_previous_timer(player):
    from sboom_ha.player_tools import get_tools

    hass, _, _, client = player
    await call(player, minutes=15)
    tools = get_tools(hass)
    before = dict(tools.timers)
    tools.store.async_save = AsyncMock(side_effect=OSError())
    try:
        await ws.ws_tools(hass, client, {"id": 2, "pair_id": PAIR_ID, "minutes": 0})
        client.send_error.assert_called_once()
        assert tools.timers == before
    finally:
        tools.close()
