"""Public catalogue actions, current track validation, and owner-only sync."""

from unittest.mock import AsyncMock

import pytest
from sboom_ha import websocket_api as ws
from sboom_ha.const import ZVUK_CLIENT_KEY

from tests.test_player_tools import player  # noqa: F401
from tests.test_stereo_targets import PAIR_ID, live  # noqa: F401


@pytest.fixture
def api(player):  # noqa: F811
    hass, _, _, client = player
    zvuk = hass.data[ZVUK_CLIENT_KEY] = AsyncMock()
    return hass, zvuk, client


async def test_stale_lyrics_and_single_seek(player):  # noqa: F811
    hass, left, right, client = player

    async def lookup(track):
        right.track.track_id = "400"
        return {"lines": [], "source": "unavailable"}

    right.lyrics.async_karaoke = lookup
    await ws.ws_lyrics(hass, client, {"id": 4, "pair_id": PAIR_ID, "track_id": "1001"})
    assert client.send_error.call_args.args[1] == "track_changed"
    left.async_execute = AsyncMock()
    await ws.ws_command(
        hass,
        client,
        {
            "id": 5,
            "entry_id": left.entry.entry_id,
            "action": "seek",
            "track_id": "other",
            "value": 13,
        },
    )
    left.async_execute.assert_not_called()


async def test_palette_and_fallback(api):
    hass, zvuk, client = api
    msg = {"id": 4, "track_id": "23", "url": "https://cdn.zvuk.com/cover.jpg"}
    zvuk.get_tracks.return_value = [{"id": "23", "palette": ["#070808", "#619c39", "bad"]}]
    await ws.ws_cover_color(hass, client, msg)
    assert client.send_result.call_args.args[1]["color"] == "#619c39"
    zvuk.dominant_cover_color.assert_not_called()
    zvuk.get_tracks.side_effect = TimeoutError
    await ws.ws_cover_color(hass, client, {**msg, "track_id": "55"})
    zvuk.dominant_cover_color.assert_awaited_once_with(msg["url"])


async def test_share_in_ws_and_automations(api):
    from sboom_ha.services import _resolve_deeplink

    hass, zvuk, client = api
    zvuk.resolve_link.return_value = ("track", "tid", "42")
    url = "https://share.zvuk.com/short"
    assert await _resolve_deeplink(hass, {"url": url}) == "staros://music?tid=42&pt=track"
    await ws.ws_play(hass, client, {"id": 11, "pair_id": PAIR_ID, "url": url})
    assert zvuk.resolve_link.await_count == 2


def test_buffering_snapshot():
    from tests._fakes import make_track

    t = make_track()
    t.buffering = True
    assert ws._serialize_track(t)["buffering"]


async def test_quick_search_with_normal_fallback(api):
    hass, zvuk, client = api
    msg = {"id": 8, "query": "AC", "quick": True}
    zvuk.quick_search.return_value = {"artists": [{"id": "7"}]}
    await ws.ws_search(hass, client, msg)
    assert client.send_result.call_args.args[1] == zvuk.quick_search.return_value
    zvuk.search.assert_not_awaited()
    zvuk.quick_search.return_value = {}
    await ws.ws_search(hass, client, msg)
    zvuk.search.assert_awaited_once()


@pytest.mark.parametrize("error", [ValueError("private-url"), RuntimeError("private-url")])
async def test_catalogue_errors_are_translatable_and_hide_transport_details(api, error, caplog):
    hass, zvuk, client = api
    zvuk.search.side_effect = error
    await ws.ws_search(hass, client, {"id": 11, "query": "personal search"})
    call = client.send_error.call_args
    assert call.kwargs["translation_key"] == "zvuk_error"
    assert call.kwargs["translation_domain"] == "sboom_ha"
    assert "private-url" not in str(call) and "private-url" not in caplog.text
