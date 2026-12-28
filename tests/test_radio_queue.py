"""Manual and private queues share the per-target playback guard."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sboom_ha import radio as engine
from sboom_ha._ha_helpers import ZVUK_CLIENT_KEY
from sboom_ha.stereo_player import stereo_registry

from tests._fakes import make_track
from tests.test_radio import call, live, page, player, radio, single, tick  # noqa: F401
from tests.test_stereo_targets import PAIR_ID


def ids(state):
    return [track["id"] for track in state["tracks"]]


@pytest.fixture
def metadata():
    async def get_tracks(requested):
        return page(*requested)["tracks"]

    return get_tracks


async def test_edit_upcoming_does_not_restart_the_pair(radio, metadata):  # noqa: F811
    _, left, right, _, zvuk, speaker = radio
    zvuk.get_tracks.side_effect = metadata
    for member in (left, right):
        member.track = make_track(track_id="10", position_sec=110)
    state = await call(radio, "enqueue", content_id="20", position="end")
    assert state["kind"] == "queue" and not state["autofill"]
    assert ids(state) == ["10", "20"] and state["current_index"] == 0
    state = await call(radio, "enqueue", content_id="30", position="next")
    assert ids(state) == ["10", "30", "20"]
    state = await call(radio, "enqueue", content_id="40", position="end")
    assert ids(state) == ["10", "30", "20", "40"]
    stale = state["revision"]
    state = await call(radio, "move", content_id="40", to_index=1, revision=stale)
    assert ids(state) == ["10", "40", "30", "20"]
    assert state["revision"] != stale
    assert await call(radio, "remove", content_id="20", revision=stale, error=True)
    state = await call(radio, "remove", content_id="20", revision=state["revision"])
    assert ids(state) == ["10", "40", "30"]
    assert left.track.position_sec == right.track.position_sec == 110
    speaker.assert_not_called()
    state = await call(radio, "select", content_id="40", revision=state["revision"])
    speaker.assert_awaited_once_with("staros://music?tid=40&pt=track", "10")
    assert state["current_index"] == 1
    assert await call(radio, "clear", revision=stale, error=True)
    state = await call(radio, "clear", revision=state["revision"])
    assert ids(state) == ["10", "40"] and state["current_id"] == "40"
    for member in (left, right):
        member.track.position_sec = member.track.duration_sec
    await tick(left, right)
    assert not (await call(radio, "status"))["active"]
    speaker.assert_awaited_once()
    zvuk.get_radio.assert_not_called()


async def test_manual_queue_idle_then_auto_advance(single, metadata):  # noqa: F811
    hass, coord, client, native = single
    coord.track = None
    hass.data[ZVUK_CLIENT_KEY].get_tracks.side_effect = metadata
    for content in ("1", "2"):
        await engine.radio_request(
            hass,
            coord,
            client.user,
            {
                "action": "enqueue",
                "content_id": content,
                "position": "end",
            },
        )
    native.assert_awaited_once()
    assert coord.track.track_id == "1"
    coord.track.position_sec = coord.track.duration_sec
    engine.affected_radio(hass, coord).observe()
    await asyncio.sleep(0.01)
    assert native.await_count == 2 and coord.track.track_id == "2"


@pytest.mark.parametrize("change", ["different_track", "pair_conflict", "source", "revoked"])
async def test_enqueue_rechecks_current_and_permissions(radio, change):  # noqa: F811
    hass, left, right, client, zvuk, speaker = radio
    for member in (left, right):
        member.track = make_track(track_id="10")

    async def changed(_):
        if change == "different_track":
            left.track = right.track = make_track(track_id="11")
        elif change == "pair_conflict":
            left.track = make_track(track_id="11")
        elif change == "source":
            left.device_state.multiroom_mode = "MASTER"
            right.device_state.multiroom_mode = "SLAVE"
        else:
            client.user.permissions.check_entity.return_value = False
        return page("20")["tracks"]

    zvuk.get_tracks.side_effect = changed
    assert await call(radio, "enqueue", content_id="20", position="end", error=True)
    assert not engine.affected_radio(hass, left)
    speaker.assert_not_called()


async def test_paused_track_and_invalid_edits(radio, metadata):  # noqa: F811
    _, left, right, _, zvuk, speaker = radio
    zvuk.get_tracks.side_effect = metadata
    state = await call(radio, "enqueue", content_id="20", position="end")
    assert state["current_id"] == left.track.track_id == right.track.track_id
    for action, extra in [
        ("remove", {"content_id": state["current_id"]}),
        ("remove", {"content_id": "99"}),
        ("move", {"content_id": "20", "to_index": 0}),
        ("move", {"content_id": "20", "to_index": True}),
        ("move", {"content_id": "20", "to_index": 2}),
        ("enqueue", {"content_id": "30", "position": "start"}),
        ("enqueue", {"content_id": "https://example.org", "position": "next"}),
    ]:
        assert (
            await call(radio, action, error=True, revision=state["revision"], **extra)
            == "invalid_args"
        )
    assert await call(radio, "clear", error=True) == "invalid_args"
    assert await call(radio, "select", content_id="20", error=True) == "invalid_args"
    assert await call(radio, "status") == state
    speaker.assert_not_called()


async def test_automation_list_keeps_repeated_tracks_without_refill(single):  # noqa: F811
    hass, coord, client, native = single
    flow = AsyncMock(return_value={**page(111, 222, 111), "source": "selection", "last": True})
    await engine.play_personal(hass, "media_player.a", client.user, flow, AsyncMock())
    wave = engine.affected_radio(hass, coord)
    assert ids(wave.snapshot()) == ["111", "222", "111"]
    assert not wave.autofill and wave.snapshot()["title"] == "Подборка Zvuk"
    for number in ("222", "111"):
        await engine.radio_request(hass, coord, client.user, {"action": "next"})
        assert coord.track.track_id == number
    assert native.await_count == 3 and flow.await_count == 1


async def test_favorites_stop_at_last_page_and_keep_owner(single):  # noqa: F811
    hass, coord, client, native = single
    flow = AsyncMock(side_effect=[
        {**page(111, 222), "source": "favorites", "last": False},
        {**page(333), "source": "favorites", "last": True},
    ])
    await engine.play_personal(hass, "media_player.a", client.user, flow, AsyncMock())
    wave = engine.affected_radio(hass, coord)
    if wave.prefetch:
        await wave.prefetch
    assert wave.snapshot()["title"] == "Избранное"
    assert not wave.autofill
    with pytest.raises(PermissionError):
        wave.check_owner(SimpleNamespace(id="other"))
    for number in ("222", "333"):
        await engine.radio_request(hass, coord, client.user, {"action": "next"})
        assert coord.track.track_id == number
    with pytest.raises(ValueError):
        await engine.radio_request(hass, coord, client.user, {"action": "next"})
    assert flow.await_count == 2 and native.await_count == 3


async def test_personal_automation_uses_one_exact_player(single):  # noqa: F811
    hass, coord, client, native = single
    flow = AsyncMock(return_value=page(111, 222, 333, 444, 555))
    verify = AsyncMock()
    with pytest.raises(ValueError):
        await engine.play_personal(hass, "media_player.missing", client.user, flow, verify)
    native.assert_not_called()
    flow.assert_not_called()
    await engine.play_personal(hass, "media_player.a", client.user, flow, verify)
    assert coord.track.track_id == "111"
    native.assert_awaited_once()
    verify.side_effect = PermissionError
    with pytest.raises(engine.AccountError):
        await engine.radio_request(hass, coord, client.user, {"action": "next"})
    native.assert_awaited_once()
    assert not engine.affected_radio(hass, coord)


async def test_personal_automation_pair_rechecks_after_loading(radio):  # noqa: F811
    hass, _, _, client, _, speaker = radio
    verify = AsyncMock()
    async def revoked():
        verify.side_effect = PermissionError
        return page(111, 222)
    with pytest.raises(engine.AccountError):
        await engine.play_personal(hass, "media_player.pair", client.user, revoked, verify)
    speaker.assert_not_called()


async def start_personal(context, callback):
    hass, _, _, client, *_ = context
    target = stereo_registry(hass).resolve_target(PAIR_ID)
    return await engine.radio_request(
        hass,
        target,
        client.user,
        {"action": "personal"},
        personal_flow=callback,
    )


async def test_personal_pages_are_isolated_and_revocable(radio):  # noqa: F811
    hass, left, _, client, zvuk, speaker = radio
    callback = AsyncMock(side_effect=[{"tracks": page(1, 2)["tracks"]}, page(2, 3, 4, 5, 6, 7, 8)])
    state = await start_personal(radio, callback)
    assert state["kind"] == "personal" and state["autofill"]
    assert ids(state) == ["1", "2"]
    assert (await call(radio, "next"))["current_id"] == "2"
    assert (await call(radio, "next"))["current_id"] == "3"
    assert callback.await_count == 2
    zvuk.get_radio.assert_not_called()
    owner = client.user
    client.user = SimpleNamespace(id="other", permissions=owner.permissions)
    for action in ("status", "clear", "enqueue", "stop", "start", "next"):
        assert await call(radio, action, kind="wave", error=True) == "unauthorized"
    assert speaker.await_count == 3
    await engine.detach_personal(hass, "other")
    assert engine.affected_radio(hass, left)
    await engine.detach_personal(hass, owner.id)
    assert not engine.affected_radio(hass, left)
    assert not (await call(radio, "status"))["active"]
    assert left.track.track_id == "3"


async def test_detach_while_loading_a_private_page(radio):  # noqa: F811
    hass, left, _, client, _, speaker = radio
    started, finish = asyncio.Event(), asyncio.Event()

    async def first_page():
        started.set()
        await finish.wait()
        return page(1, 2, 3)

    task = asyncio.create_task(start_personal(radio, first_page))
    await asyncio.wait_for(started.wait(), 1)
    await engine.detach_personal(hass, client.user.id)
    finish.set()
    with pytest.raises(ValueError):
        await task
    assert not engine.affected_radio(hass, left)
    speaker.assert_not_called()


async def test_clearing_during_prefetch_prevents_autofill(radio):  # noqa: F811
    started = asyncio.Event()

    async def fetch(*args, **kwargs):
        if not kwargs["cursor"]:
            return page(1, 2)
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return page(3, 4)

    radio[4].get_radio.side_effect = fetch
    state = await call(radio, kind="wave")
    await asyncio.wait_for(started.wait(), 1)
    state = await call(radio, "clear", revision=state["revision"])
    assert not state["autofill"]
    await asyncio.sleep(0)
    assert ids(await call(radio, "status")) == ["1"]
    assert await call(radio, "next", error=True)
    radio[5].assert_awaited_once()


async def test_first_enqueue_is_atomic_for_concurrent_status(single):  # noqa: F811
    hass, coord, client, native = single
    coord.track = None
    started, finish = asyncio.Event(), asyncio.Event()

    async def lookup(requested):
        started.set()
        await finish.wait()
        return page(*requested)["tracks"]

    hass.data[ZVUK_CLIENT_KEY].get_tracks.side_effect = lookup
    request = engine.radio_request
    adding = asyncio.create_task(
        request(
            hass,
            coord,
            client.user,
            {
                "action": "enqueue",
                "content_id": "7",
                "position": "end",
            },
        )
    )
    await asyncio.wait_for(started.wait(), 1)
    reading = asyncio.create_task(request(hass, coord, client.user, {"action": "status"}))
    await asyncio.sleep(0)
    finish.set()
    changed, observed = await asyncio.gather(adding, reading)
    assert changed == observed
    assert observed["current_id"] == "7"
    native.assert_awaited_once()


async def test_private_flow_errors_do_not_echo_authenticated_client_data(radio):  # noqa: F811
    hass, left, _, _, _, speaker = radio
    with pytest.raises(ValueError) as error:
        await start_personal(radio, AsyncMock(side_effect=RuntimeError("private account details")))
    assert "private" not in str(error.value)
    assert not engine.affected_radio(hass, left)
    with pytest.raises(engine.AccountError, match="expired"):
        await start_personal(radio, AsyncMock(side_effect=engine.AccountError("expired")))
    speaker.assert_not_called()


async def test_readding_an_existing_track_repositions_it(radio, metadata):  # noqa: F811
    _, left, right, _, zvuk, speaker = radio
    for member in (left, right):
        member.track = make_track(track_id="10")
    zvuk.get_tracks.side_effect = metadata
    for tid, position in (("20", "end"), ("30", "end"), ("30", "next")):
        state = await call(radio, "enqueue", content_id=tid, position=position)
    assert ids(state) == ["10", "30", "20"]
    assert zvuk.get_tracks.await_count == 2
    assert (
        await call(radio, "enqueue", content_id="10", position="next", error=True) == "invalid_args"
    )
    assert await call(radio, "status") == state
    speaker.assert_not_called()


async def test_personal_ws_keeps_account_revision_out_of_queue_and_checks_skip(radio, monkeypatch):  # noqa: F811
    from sboom_ha import websocket_api as ws

    hass, left, _, client, _, speaker = radio
    manager = AsyncMock()
    manager.status.return_value = {"connected": True, "revision": "account-revision"}
    manager.request.return_value = page(1, 2, 3, 4, 5)
    hass.data["zvuk_account_api"] = manager
    state = await call(radio, "personal")
    manager.request.assert_awaited_once_with(
        "one", {"action": "flow", "revision": "account-revision"}
    )
    assert state["kind"] == "personal" and "account-revision" not in repr(state)
    owner = client.user
    client.user = SimpleNamespace(id="two", permissions=owner.permissions)
    client.reset_mock()
    await ws.ws_command(hass, client, {"id": 7, "pair_id": PAIR_ID, "action": "next"})
    assert client.send_error.call_args.args[1] == "unauthorized"
    engine.check_access(
        hass, client.user, engine.affected_radio(hass, left).target, control=True, queue=False
    )
    speaker.assert_awaited_once()


async def test_waiting_status_cannot_read_new_owners_private_stream(radio):  # noqa: F811
    hass, left, _, client, _, _ = radio
    await call(radio, kind="wave")
    old = engine.affected_radio(hass, left)
    other = SimpleNamespace(id="two", permissions=client.user.permissions)
    async with old.lock:
        reading = asyncio.create_task(
            engine.radio_request(hass, old.target, other, {"action": "status"})
        )
        await asyncio.sleep(0)
        assert not reading.done()
        await start_personal(radio, AsyncMock(return_value=page(111, 222, 333, 444, 555)))
    with pytest.raises(PermissionError):
        await reading


@pytest.mark.parametrize("source", ["BLUETOOTH", "RADIO", "PODCAST"])
async def test_do_not_attach_to_unsupported_active_source(single, source):  # noqa: F811
    hass, coord, client, native = single
    coord.track = make_track()
    coord.track.media_source = source
    with pytest.raises(ValueError):
        await engine.radio_request(
            hass,
            coord,
            client.user,
            {
                "action": "enqueue",
                "content_id": "99",
                "position": "end",
            },
        )
    hass.data[ZVUK_CLIENT_KEY].get_tracks.assert_not_called()
    native.assert_not_called()
    assert not engine.affected_radio(hass, coord)
