"""Account details are private. Only explicit administrative sharing enables HA controls."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.exceptions import HomeAssistantError
from sboom_ha import music_account as accounts
from sboom_ha import websocket_api as ws
from sboom_ha import zvuk_sharing as sharing
from sboom_ha.zvuk_personal import PersonalAuthError, PersonalError


@pytest.fixture
async def linked(monkeypatch):
    client = AsyncMock()
    client.validate.return_value = "1234"
    client.profile.return_value = {
        "name": "My profile",
        "registered": "2024-01-03",
        "allow_explicit": False,
        "email": "redacted",
        "token": "redacted",
        "external_profile": {"name": "redacted"},
    }
    client.collection.return_value = {
        "tracks": ["12", "45"],
        "artists": ["39"],
        "releases": [],
        "playlists": ["67"],
        "history": ["12", "45"],
    }
    client.hidden.return_value = {"tracks": ["45"], "artists": []}
    user = SimpleNamespace(is_admin=True, is_active=True, id="one")
    hass = SimpleNamespace(
        data={}, auth=SimpleNamespace(async_get_user=AsyncMock(return_value=user))
    )
    coord = SimpleNamespace(track_id="12")
    monkeypatch.setattr(sharing, "speaker", lambda h, e: coord if e == "room" else None)
    monkeypatch.setattr(sharing, "track_on", lambda c: c.track_id)
    manager = hass.data[accounts._KEY] = accounts.MusicAccounts(hass, factory=lambda token: client)
    rev = (await manager.connect("one", "fake-personal-token", ""))["revision"]

    async def call(action, **fields):
        return await manager.request("one", {"action": action, "revision": rev, **fields})

    yield SimpleNamespace(
        hass=hass, manager=manager, user=user, client=client, coord=coord, rev=rev, call=call
    )
    await manager.close()


async def test_profile_allowlist_and_statistics(linked):
    p = await linked.call("profile")
    assert p["name"] == "My profile" and p["allow_explicit"] is False
    assert "redacted" not in repr(p) and p.get("shared_entry_id") is None
    assert p["counts"]["tracks"] == 2 and p["synced_at"]
    linked.client.listening_history.return_value = ["12", "45", "12", "999"]
    linked.client.get_tracks.return_value = [
        {"id": "45", "title": "Same title", "artists": [{"id": "7", "title": "Artist"}]},
        {"id": "12", "title": "Same title", "artists": [{"id": "7", "title": "Artist"}]},
    ]
    linked.client.social_counts.return_value = {"followers": 2, "following": 8}
    stats = await linked.call("statistics")
    assert stats["total"] == 4 and stats["unique"] == 3
    assert stats["followers"] == 2 and stats["following"] == 8
    assert stats["artists"] == [{"title": "Artist", "count": 3}]
    assert [row["count"] for row in stats["tracks"]] == [2, 1]
    linked.client.social_counts.side_effect = PersonalError("unavailable")
    assert (await linked.call("statistics"))["artists"] == stats["artists"]
    assert "My profile" not in repr(await linked.manager.store.async_load())


@pytest.mark.parametrize("kind", ["track", "artist", "release", "playlist", "podcast"])
async def test_collection_mutation(linked, kind):
    await linked.call("profile")
    result = await linked.call("favorite", kind=kind, content_id="42", enabled=True)
    assert result["enabled"] is True
    linked.client.set_collection.assert_awaited_once_with(kind, "42", True)
    if kind != "podcast":
        result = await linked.call("membership", kind=kind, content_id="42")
        assert result["favorite"]
    await linked.call("favorite", kind=kind, content_id="42", enabled=False)
    assert linked.client.set_collection.await_count == 2


async def test_hidden_and_missing_metadata(linked):
    linked.client.get_cards.return_value = []
    hidden = await linked.call("hidden")
    assert hidden["tracks"][0]["id"] == "45" and hidden["next_offset"] is None
    result = await linked.call("membership", kind="track", content_id="45")
    assert result["hidden"] and result["favorite"]
    await linked.call("hide", kind="artist", content_id="39", enabled=True)
    linked.client.set_hidden.assert_awaited_once_with("artist", "39", True)
    with pytest.raises(accounts.AccountError):
        await linked.call("hide", kind="release", content_id="39", enabled=True)
    with pytest.raises(accounts.AccountError):
        await linked.call("favorite", kind="track", content_id="45", enabled="false")
    linked.client.set_collection.assert_not_called()


async def test_visibility_episodes_podcasts(linked):
    await linked.call("visibility", content_id="67", enabled=False)
    linked.client.set_playlist_public.assert_awaited_once_with("67", False)
    with pytest.raises(accounts.AccountError):
        await linked.call("visibility", content_id="67")
    for action, method in [("episodes", "listened_episodes"), ("podcasts", "podcasts")]:
        getattr(linked.client, method).return_value = {action: [{"id": "333"}]}
        assert (await linked.call(action))[action] == [{"id": "333"}]


async def test_owner_only_no_token_or_secondary_profile(linked):
    conn = SimpleNamespace(user=SimpleNamespace(id="two"), send_result=Mock(), send_error=Mock())
    await ws.ws_account(linked.hass, conn, {"action": "profile", "id": 9, "revision": linked.rev})
    conn.send_result.assert_not_called()
    linked.client.profile.assert_not_called()
    assert await sharing.shared_counts(linked.hass, "room") is None
    with pytest.raises(HomeAssistantError):
        await sharing.press_shared(linked.hass, "room", "favorite", "12")
    linked.client.set_collection.assert_not_called()


async def test_bound_speaker_guard_opt_in_and_logout(linked):
    notify = Mock()
    unsub = sharing.subscribe_shared(linked.hass, "room", notify)
    linked.user.is_admin = False
    with pytest.raises(accounts.AccountError):
        await linked.call("share", entry_id="room", enabled=True)
    linked.user.is_admin = True
    with pytest.raises(accounts.AccountError):
        await linked.call("share", entry_id="unknown", enabled=True)
    assert (await linked.call("share", entry_id="room", enabled=True))["shared_entry_id"] == "room"
    assert notify.called
    assert await sharing.shared_counts(linked.hass, "room") == {
        "tracks": 2,
        "artists": 1,
        "releases": 0,
        "playlists": 1,
    }
    with pytest.raises(HomeAssistantError):
        await sharing.press_shared(linked.hass, "room", "favorite", "333")
    linked.client.set_collection.assert_not_called()
    await sharing.press_shared(linked.hass, "room", "unfavorite", "12")
    linked.client.set_collection.assert_awaited_once_with("track", "12", False)
    assert (await sharing.shared_counts(linked.hass, "room"))["tracks"] == 1
    await sharing.press_shared(linked.hass, "room", "hide", "12")
    linked.client.set_hidden.assert_awaited_once_with("track", "12", True)
    await sharing.press_shared(linked.hass, "room", "refresh", None)
    assert (await sharing.shared_counts(linked.hass, "room"))["tracks"] == 2
    linked.user.is_admin = False
    assert await sharing.shared_counts(linked.hass, "room") is None
    with pytest.raises(HomeAssistantError):
        await sharing.press_shared(linked.hass, "room", "favorite", "12")
    linked.user.is_admin = True
    unsub()
    notify.reset_mock()
    await linked.call("disconnect")
    assert await sharing.shared_counts(linked.hass, "room") is None
    notify.assert_not_called()


async def test_no_overwriting_another_binding_and_no_transfer(linked):
    await linked.call("share", entry_id="room", enabled=True)
    other = await linked.manager.connect("two", "fake-personal-token-other", "")
    linked.hass.auth.async_get_user.return_value = SimpleNamespace(
        is_admin=True, is_active=True, id="two"
    )
    with pytest.raises(accounts.AccountError, match="entry_in_use"):
        await linked.manager.request(
            "two", {**other, "action": "share", "entry_id": "room", "enabled": True}
        )
    await linked.manager.connect("one", "fake-personal-token-new", linked.rev)
    assert await sharing.shared_counts(linked.hass, "room") is None


async def test_unshare_offline_and_expiry(linked):
    await linked.call("share", entry_id="room", enabled=True)
    linked.client.validate.side_effect = TimeoutError
    await linked.call("share", enabled=False)
    assert await sharing.shared_counts(linked.hass, "room") is None
    linked.client.validate.side_effect = None
    await linked.call("share", entry_id="room", enabled=True)
    linked.client.set_hidden.side_effect = PersonalAuthError("revoked")
    with pytest.raises(HomeAssistantError):
        await sharing.press_shared(linked.hass, "room", "hide", "12")
    assert (await linked.manager.status("one"))["expired"]
    assert await sharing.shared_counts(linked.hass, "room") is None


async def test_track_changes_while_waiting_for_client(linked, monkeypatch):
    await linked.call("share", entry_id="room", enabled=True)

    async def delayed_client(*_):
        linked.coord.track_id = "45"
        return linked.client

    monkeypatch.setattr(linked.manager, "_client", delayed_client)
    with pytest.raises(HomeAssistantError):
        await sharing.press_shared(linked.hass, "room", "favorite", "12")
    linked.client.set_collection.assert_not_called()


async def test_bad_listener_cannot_interrupt_a_grant(linked):
    unsub = sharing.subscribe_shared(linked.hass, "room", Mock(side_effect=RuntimeError))
    assert (await linked.call("share", entry_id="room", enabled=True))["shared_entry_id"] == "room"
    unsub()
