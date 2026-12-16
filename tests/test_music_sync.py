"""No saved account data or transmitted URLs in the optional desktop helper."""

import pytest

from tools.sync_zvuk import endpoint, extract


def test_minimal_snapshot():
    response = {
        "data": {
            "collection": {
                "tracks": [{"id": "7"}, {"id": "7"}],
                "artists": [{"id": 2}],
                "playlists": [],
                "releases": [],
            },
            "listeningHistory": [{"mediaContent": {"id": 10}}, {"mediaContent": {}}],
        }
    }
    assert extract(response) == {
        "tracks": ["7"],
        "artists": ["2"],
        "releases": [],
        "playlists": [],
        "history": ["10"],
    }
    with pytest.raises(ValueError):
        extract({"errors": [{"message": "bad"}], **response})
    with pytest.raises(ValueError):
        extract({"data": {"collection": {}}})


def test_ha_address():
    assert endpoint("https://test.local:8123/") == "wss://test.local:8123/api/websocket"
    assert endpoint("http://127.0.0.1:8123") == "ws://127.0.0.1:8123/api/websocket"
    for url in [
        "http://192.168.1.1",
        "https://user@example.com",
        "https://host/foo",
        "http://localhost.example.com",
    ]:
        with pytest.raises(ValueError):
            endpoint(url)


async def test_sync_never_sends_music_auth_to_ha():
    from unittest.mock import AsyncMock, MagicMock

    from tools.sync_zvuk import send

    ws = AsyncMock()
    session = MagicMock()
    session.ws_connect.return_value.__aenter__.return_value = ws
    ws.receive_json.side_effect = [
        {"type": "auth_required"},
        {"type": "auth_ok"},
        {"id": 1, "success": True, "result": {"connected": True}},
    ]
    await send(session, "wss://example.test/api/websocket", "sample", {"history": ["8"]})
    assert ws.send_json.await_args_list[1].args[0] == {
        "type": "sboom/music",
        "action": "sync_library",
        "collection": {"history": ["8"]},
        "id": 1,
    }


async def test_profile_and_collection_validation():
    from unittest.mock import MagicMock

    from tools.sync_zvuk import fetch

    def reply(data, status=200):
        response = MagicMock()
        response.status = status

        async def json():
            return data

        response.json = json
        ctx = MagicMock()
        ctx.__aenter__.return_value = response
        return ctx

    session = MagicMock()
    session.get.side_effect = [
        reply({}, 307),
        reply({"result": {"is_anonymous": False}}),
        reply({}, 307),
        reply({"result": {"is_anonymous": True}}),
        reply({}, 307),
        reply({}, 307),
    ]
    session.post.return_value = reply(
        {
            "data": {
                "collection": {
                    "tracks": [],
                    "artists": [],
                    "releases": [],
                    "playlists": [{"id": "4"}],
                },
                "listeningHistory": [],
            }
        }
    )
    assert (await fetch(session, "example"))["playlists"] == ["4"]
    assert session.get.call_args_list[0].kwargs == {"allow_redirects": False}
    assert session.post.call_args.kwargs["allow_redirects"] is False
    with pytest.raises(ValueError, match="профиль"):
        await fetch(session, "guest")
    with pytest.raises(ValueError, match="перенаправление"):
        await fetch(session, "redirect")
    session.post.assert_called_once()


def test_malformed_snapshot_not_sent():
    source = {"tracks": [{}], "playlists": [], "artists": [], "releases": []}
    with pytest.raises(ValueError):
        extract({"data": {"collection": source, "listeningHistory": []}})


@pytest.mark.parametrize("status", [200, 307, 400, 401, 409, 503])
async def test_connect_explicit_private_post(status):
    from unittest.mock import AsyncMock, MagicMock

    from tools.sync_zvuk import connect

    session = MagicMock()
    response = session.post.return_value.__aenter__.return_value
    response.status = status
    response.json = AsyncMock(return_value={"connected": True})
    request = connect(session, endpoint("https://example.test:8123/"), "music-secret", "ha-secret")
    if status == 200:
        await request
    else:
        with pytest.raises(ValueError) as error:
            await request
        assert "secret" not in str(error.value)
    session.post.assert_called_once_with(
        "https://example.test:8123/api/sboom_ha/zvuk/account",
        headers={"Authorization": "Bearer ha-secret"},
        json={"token": "music-secret", "revision": ""},
        allow_redirects=False,
    )
