"""Public contract of the standalone speaker provider."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import sboom_ha
from sboom_ha import websocket_api as ws

from tests.test_player_tools import player  # noqa:F401
from tests.test_stereo_targets import live  # noqa:F401


def test_standalone_has_no_panel_or_private_account_commands():
    assert not hasattr(sboom_ha, "_async_register_panel")
    names = {cmd.__name__ for cmd in ws._COMMANDS}
    assert {"ws_devices", "ws_search", "ws_play", "ws_lyrics", "ws_capabilities"} <= names
    assert not names & {"ws_account", "ws_music"}


async def test_capabilities_obey_player_visibility(player):  # noqa:F811
    hass, _, _, client = player
    ws.ws_capabilities(hass, client, {"id": 10})
    state = client.send_result.call_args.args[1]
    assert state["version"] == 1 and state["ready"]
    assert "music" in state["features"]
    client.user = SimpleNamespace(
        id="guest", permissions=SimpleNamespace(check_entity=lambda *_: False)
    )
    ws.ws_capabilities(hass, client, {"id": 11})
    assert client.send_result.call_args.args[1] == {"version": 1, "ready": False, "features": []}


@pytest.mark.parametrize(
    "command", ["sboom/command", "sboom/play", "sboom/bluetooth", "sboom/state"]
)
async def test_registered_route_rejects_missing_or_denied_target(player, command):  # noqa:F811
    hass, left, _, client = player
    msg = {"id": 5, "type": command}
    fn = Mock()
    guarded = ws.authorized(fn)
    guarded(hass, client, msg)
    fn.assert_not_called()
    client.user = SimpleNamespace(
        id="guest", permissions=SimpleNamespace(check_entity=lambda *_: False)
    )
    guarded(hass, client, {**msg, "entry_id": left.entry.entry_id})
    fn.assert_not_called()
    assert client.send_error.call_args.args[1] == "unauthorized"
