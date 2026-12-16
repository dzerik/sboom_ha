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


async def call(api, action, error=False, **fields):
    hass, _, client = api
    client.reset_mock()
    await ws.ws_music(hass, client, {"id": 8, "action": action, **fields})
    if error:
        client.send_result.assert_not_called()
        return client.send_error.call_args.args[1]
    client.send_error.assert_not_called()
    return client.send_result.call_args.args[1]


async def test_pages(api):
    _, zvuk, _ = api
    zvuk.get_discover.return_value = {"playlists": []}
    assert (await call(api, "discover"))["playlists"] == []
    await call(api, "playlist", content_id="5", offset=50)
    zvuk.get_playlist.assert_awaited_once_with("5", 50)
    await call(api, "discography", content_id="45", cursor="2")
    zvuk.get_discography.assert_awaited_once_with("45", "2")
    zvuk.get_cards.return_value = []
    zvuk.resolve_link.return_value = ("track", "tid", "25")
    assert (await call(api, "resolve", url="https://zvuk.com/track/25"))["id"] == "25"
    zvuk.resolve_link.return_value = None
    assert await call(api, "resolve", url="https://example.com", error=True) == "invalid_args"
    assert await call(api, "playlist", error=True) == "invalid_args"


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


def collection(**changes):
    return {
        "tracks": ["42", "43"],
        "playlists": ["5"],
        "releases": [],
        "artists": [],
        "history": ["9"],
        **changes,
    }


async def test_user_snapshots(api):
    _, zvuk, client = api
    assert not (await call(api, "library"))["connected"]
    assert (await call(api, "sync_library", collection=collection()))["connected"]
    zvuk.get_tracks.return_value = [{"id": "42", "title": "Intro", "artists": [{"title": "Test"}]}]
    result = await call(api, "library", section="favorites")
    assert result["tracks"][0]["artists"] == ["Test"]
    zvuk.get_tracks.assert_awaited_with(["42", "43"])
    await call(api, "library", section="history")
    zvuk.get_tracks.assert_awaited_with(["9"])
    client.user.id = "another"
    assert not (await call(api, "library"))["connected"]
    client.user.id = "one"
    assert (await call(api, "library"))["connected"]
    assert not (await call(api, "disconnect_library"))["connected"]
    assert not (await call(api, "library"))["connected"]


@pytest.mark.parametrize(
    "invalid",
    [
        collection(extra="foo"),
        collection(tracks=[42]),
        collection(artists=["X"]),
        {},
        collection(history=["1"] * 101),
    ],
)
async def test_reject_unknown_snapshot_data(api, invalid):
    assert await call(api, "sync_library", collection=invalid, error=True) == "invalid_args"
    assert not (await call(api, "library"))["connected"]


async def test_share_in_ws_and_automations(api):
    from sboom_ha.services import _resolve_deeplink

    hass, zvuk, client = api
    zvuk.resolve_link.return_value = ("track", "tid", "42")
    url = "https://share.zvuk.com/short"
    assert await _resolve_deeplink(hass, {"url": url}) == "staros://music?tid=42&pt=track"
    await ws.ws_play(hass, client, {"id": 11, "pair_id": PAIR_ID, "url": url})
    assert zvuk.resolve_link.await_count == 2


async def test_library_pages(api):
    _, zvuk, _ = api
    await call(api, "sync_library", collection=collection(tracks=[str(i + 1) for i in range(52)]))
    zvuk.get_tracks.return_value = []
    assert (await call(api, "library"))["next_offset"] == 50
    assert (await call(api, "library", offset=50))["next_offset"] is None
    zvuk.get_tracks.assert_awaited_with(["51", "52"])


def test_buffering_snapshot():
    from tests._fakes import make_track

    t = make_track()
    t.buffering = True
    assert ws._serialize_track(t)["buffering"]


async def test_public_cards_and_share_titles(api):
    from sboom_ha.zvuk_client import ZvukClient

    hass, _, client = api
    music = hass.data[ZVUK_CLIENT_KEY] = ZvukClient()
    music._graphql = AsyncMock(return_value={"getArtists": [{"id": "9", "title": "Исполнитель"}]})
    assert (await call((hass, music, client), "resolve", url="https://zvuk.com/artist/9"))[
        "title"
    ] == "Исполнитель"
    assert (await music.get_cards("artist", ["9"]))[0]["id"] == "9"
    with pytest.raises(ValueError):
        await music.get_cards("unknown", ["9"])


async def test_removal_revokes_running_refresh(api):
    first = await call(api, "sync_library", collection=collection())
    updated = await call(api, "sync_library", collection=collection(), revision=first["revision"])
    assert updated["revision"] != first["revision"]
    await call(api, "disconnect_library")
    assert (
        await call(
            api, "sync_library", collection=collection(), revision=updated["revision"], error=True
        )
        == "invalid_args"
    )
    assert not (await call(api, "library"))["connected"]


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


async def test_guest_spoken_catalogue(api):
    _, zvuk, _ = api
    zvuk.catalogue.return_value = {"search": {"podcasts": {"items": [{"id": 8, "title": "Сон"}]}}}
    result = await call(api, "spoken_search", query="сон")
    assert result["podcasts"][0]["id"] == "8"
    assert await call(api, "book", content_id="x", error=True) == "invalid_args"
    zvuk.catalogue.return_value = {"getBooks": [{"id": 9, "chapters": [{"id": 42}]}]}
    result = await call(api, "book", content_id="9")
    assert result["items"][0]["pt"] == "podcast"
