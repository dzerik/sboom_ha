"""The active HA user is the sole owner of a connected music profile."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sboom_ha import music_account as accounts


@pytest.fixture
def client():
    client = AsyncMock()
    client.validate.return_value = "321"
    client.collection.return_value = {
        "tracks": ["23"],
        "history": [],
        "playlists": [],
        "artists": [],
        "releases": [],
    }
    return client


@pytest.fixture
def manager(client):
    return accounts.MusicAccounts(SimpleNamespace(data={}), factory=lambda token: client)


async def test_isolation_and_restart(manager, client):
    assert not (await manager.status("one"))["connected"]
    status = await manager.connect("one", "fake-personal-token", "")
    assert status["connected"] and not status["expired"]
    assert set(status) == {"connected", "expired", "revision"}
    assert "fake-personal-token" not in repr(status)
    assert not (await manager.status("two"))["connected"]
    with pytest.raises(accounts.AccountError):
        await manager.request("two", {"action": "flow", "revision": status["revision"]})
    client.flow.assert_not_called()
    assert await manager.status("one") == status
    await manager.close()
    assert client.aclose.await_count == 1
    restored = accounts.MusicAccounts(SimpleNamespace(data={}), factory=lambda token: client)
    restored.store = manager.store
    assert await restored.status("one") == status
    await restored.close()


async def test_guard_edits(manager, client):
    state = await manager.connect("one", "fake-personal-token", "")
    auth = {"revision": state["revision"], "content_id": "56"}
    client.playlist.return_value = {"id": "56", "owned": True, "edit_ids": ["12", "12", "14"]}
    snap = await manager.request("one", {"action": "playlist", **auth})
    with pytest.raises(accounts.AccountError):
        await manager.request("one", {"action": "update", **auth, "track_ids": ["15"]})
    client.update_playlist.assert_not_called()
    move = {
        "action": "update",
        **auth,
        "edit_revision": snap["edit_revision"],
        "track_ids": ["14", "12", "12"],
    }
    await manager.request("one", move)
    client.update_playlist.assert_awaited_once_with(
        "56", ["14", "12", "12"], expected_ids=["12", "12", "14"]
    )
    client.playlist.return_value = {"id": "56", "owned": True, "edit_ids": ["15"]}
    with pytest.raises(accounts.AccountError):
        await manager.request("one", move)
    assert client.update_playlist.await_count == 1


async def test_replacement_does_not_destroy_an_existing_account(manager, client):
    state = await manager.connect("one", "fake-personal-token", "")
    client.validate.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        await manager.connect("one", "fake-replacement", state["revision"])
    assert await manager.status("one") == state
    with pytest.raises(accounts.AccountError):
        await manager.connect("one", "fake-replacement", "")


async def test_revoke_rejects_stale_request(manager, client):
    state = await manager.connect("one", "fake-personal-token", "")
    rev = state["revision"]
    assert (await manager.request("one", {"action": "sync", "revision": rev}))["connected"]
    client.get_tracks.return_value = [{"id": "23", "artists": [], "title": "demo"}]
    page = await manager.request("one", {"action": "library", "revision": rev})
    assert page["tracks"][0]["id"] == "23"
    await manager.request("one", {"action": "disconnect", "revision": rev})
    assert not (await manager.status("one"))["connected"]
    assert await manager.store.async_load() == {}
    with pytest.raises(accounts.AccountError):
        await manager.request("one", {"action": "flow", "revision": rev})
    client.flow.assert_not_called()


async def test_http_connect_does_not_echo_token(manager, client, monkeypatch):
    from sboom_ha import account_view, radio

    monkeypatch.setattr(account_view, "get_accounts", lambda hass: manager)
    monkeypatch.setattr(radio, "detach_personal", AsyncMock())
    request = SimpleNamespace(
        content_type="application/json",
        content_length=60,
        json=AsyncMock(return_value={"token": "fake-personal-token", "revision": ""}),
    )
    user = SimpleNamespace(id="one")
    result = await account_view.connect_response(manager.hass, user, request)
    assert result.status == 200 and "fake-personal-token" not in result.text
    assert (await manager.status("one"))["connected"]
    assert not (await manager.status("two"))["connected"]
    assert (await account_view.connect_response(manager.hass, None, request)).status == 401
    request.json.return_value = {"token": "fake-personal-token", "owner": "two"}
    assert (await account_view.connect_response(manager.hass, user, request)).status == 400
    assert client.validate.await_count == 1


async def test_ws_no_token_injection(manager, client, monkeypatch):
    from unittest.mock import Mock

    from sboom_ha import websocket_api as ws

    monkeypatch.setattr(ws, "get_accounts", lambda hass: manager)
    connection = SimpleNamespace(
        user=SimpleNamespace(id="one"), send_result=Mock(), send_error=Mock()
    )
    await ws.ws_account(manager.hass, connection, {"id": 7, "action": "status"})
    assert connection.send_result.call_args.args[1]["connected"] is False
    await ws.ws_account(manager.hass, connection, {"id": 8, "action": "recommendations"})
    assert connection.send_error.called
    client.recommendations.assert_not_called()
    state = await manager.connect("one", "fake-personal-token", "")
    client.recommendations.return_value = {"playlists": []}
    await ws.ws_account(
        manager.hass,
        connection,
        {"id": 9, "action": "recommendations", "revision": state["revision"]},
    )
    connection.send_result.assert_called_with(9, {"playlists": []})
    connection.user.id = "other"
    await ws.ws_account(
        manager.hass,
        connection,
        {"id": 10, "action": "recommendations", "revision": state["revision"]},
    )
    assert connection.send_error.call_args.args[0] == 10
    assert client.recommendations.await_count == 1


async def test_logout_and_profile_errors(manager, client, monkeypatch):
    from sboom_ha import radio
    from sboom_ha.zvuk_personal import PersonalAuthError, PersonalError

    monkeypatch.setattr(radio, "detach_personal", AsyncMock())
    state = await manager.connect("one", "fake-personal-token", "")
    msg = {"action": "recommendations", "revision": state["revision"]}
    client.recommendations.side_effect = PersonalError("unavailable")
    with pytest.raises(PersonalError):
        await manager.request("one", msg)
    assert await manager.status("one") == state
    radio.detach_personal.assert_not_called()
    client.recommendations.side_effect = PersonalAuthError("guest")
    with pytest.raises(accounts.AccountError, match="expired"):
        await manager.request("one", msg)
    radio.detach_personal.assert_awaited_once_with(manager.hass, "one")
    current = await manager.status("one")
    assert current["expired"] and not current["connected"]
    assert "fake-personal-token" not in repr(await manager.store.async_load())


async def test_original_for_current_track_only(manager, client):
    data = {"source": "unavailable", "lines": [], "track_id": "42"}
    assert await manager.karaoke("one", data, 80) == data
    client.lyrics.assert_not_called()
    await manager.connect("one", "fake-personal-token", "")
    client.lyrics.return_value = {
        "lyrics": "[00:02.03]Один",
        "type": "subtitle",
        "translation": "One",
    }
    result = await manager.karaoke("one", data, 80)
    assert result["lines"][0]["text"] == "Один" and result["source"] == "Звук"
    assert result["lines"][0]["start"] == pytest.approx(2.03)
    assert result["translation"] == "One"
    words = {"source": "lrc.red", "track_id": "42", "lines": [{"words": [{"text": "x"}]}]}
    assert (await manager.karaoke("one", words, 80))["lines"] == words["lines"]
    assert await manager.karaoke("another", data, 80) == data
    client.lyrics.side_effect = TimeoutError
    assert await manager.karaoke("one", data, 80) == data
