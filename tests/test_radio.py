"""Radio is tied to a physical target, independent of the dashboard connection."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sboom_ha import websocket_api as ws
from sboom_ha._ha_helpers import ZVUK_CLIENT_KEY
from sboom_ha.stereo_player import StereoTarget

from tests._fakes import make_track
from tests.test_player_tools import player  # noqa: F401
from tests.test_stereo_entities import notify
from tests.test_stereo_targets import PAIR_ID, live  # noqa: F401


def page(*ids, cursor=5):
    return {"tracks": [{"id": str(i), "title": f"Track {i}"} for i in ids], "cursor": cursor}


@pytest.fixture
async def radio(player, monkeypatch):  # noqa: F811
    hass, left, right, client = player
    hass.async_create_task = asyncio.create_task
    hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=client.user))
    zvuk = AsyncMock()
    hass.data[ZVUK_CLIENT_KEY] = zvuk
    zvuk.get_radio.return_value = page(42, 42, 43, 44, 45, 46)

    async def play(url, replace, release_id=None):
        for coord in [left, right]:
            coord.track = make_track(track_id=url.split("tid=")[1].split("&")[0])
        return True

    speaker = AsyncMock(side_effect=play)
    monkeypatch.setattr(StereoTarget, "async_play_catalog", speaker)
    yield hass, left, right, client, zvuk, speaker
    from sboom_ha.radio import close_radio

    close_radio(hass)


async def call(radio, action="start", *, error=False, **fields):
    hass, _, _, client, *_ = radio
    client.reset_mock()
    await ws.ws_radio(hass, client, {"id": 34, "pair_id": PAIR_ID, "action": action, **fields})
    if error:
        client.send_result.assert_not_called()
        return client.send_error.call_args.args[1]
    client.send_error.assert_not_called()
    return client.send_result.call_args.args[1]


async def test_manual_queue(radio):
    hass, _left, right, client, _zvuk, speaker = radio
    state = await call(radio, kind="artist", seed="9")
    assert state["title"] == "Автоподбор по артисту"
    assert state["current_id"] == "42"
    assert [t["id"] for t in state["tracks"]] == ["42", "43", "44", "45", "46"]
    assert (await call(radio, "next"))["current_id"] == "43"
    assert speaker.call_args.args[1] == "42"
    assert (await call(radio, "previous"))["current_id"] == "42"
    assert (await call(radio, "select", content_id="44"))["current_id"] == "44"
    assert await call(radio, "select", content_id="8", error=True)
    client.reset_mock()
    await ws.ws_command(hass, client, {"id": 9, "pair_id": PAIR_ID, "action": "next"})
    client.send_error.assert_not_called()
    assert (await call(radio, "status"))["current_id"] == "45"
    assert not (await call(radio, "stop"))["active"]
    assert right.track.track_id == "45"


async def tick(left, right):
    notify(left)
    notify(right)
    await asyncio.sleep(0.01)


async def test_auto_transition_once_and_external_selection(radio):
    _hass, left, right, _, _zvuk, speaker = radio
    await call(radio, kind="wave", mood=0, energy=0.3, popular=0)
    for c in (left, right):
        c.track.playing = False
        c.track.position_sec = 10
    await tick(left, right)
    assert speaker.await_count == 1
    for c in (left, right):
        c.track.position_sec = c.track.duration_sec
    await tick(left, right)
    assert speaker.await_count == 2
    assert (await call(radio, "status"))["current_id"] == "43"
    for c in (left, right):
        c.track = make_track(track_id="500")
    await tick(left, right)
    assert not (await call(radio, "status"))["active"]
    assert speaker.await_count == 2


async def test_stop_during_fetch(radio):
    *_, zvuk, speaker = radio
    started, finish = asyncio.Event(), asyncio.Event()

    async def fetch(*args, **kwargs):
        started.set()
        await finish.wait()
        return page(1, 2)

    zvuk.get_radio.side_effect = fetch
    task = asyncio.create_task(call(radio, kind="wave", error=True))
    await asyncio.wait_for(started.wait(), 1)
    await call(radio, "stop")
    radio[3].reset_mock()
    finish.set()
    await task
    speaker.assert_not_called()


async def test_check_permissions_again_at_transition(radio):
    _hass, left, right, client, _, speaker = radio
    await call(radio, kind="wave")
    client.user.permissions.check_entity.return_value = False
    for c in (left, right):
        c.track.position_sec = c.track.duration_sec
    await tick(left, right)
    speaker.assert_awaited_once()
    client.user.permissions.check_entity.return_value = True
    assert not (await call(radio, "status"))["active"]


@pytest.mark.parametrize(
    "args",
    [
        {"kind": "artist"},
        {"kind": "track", "seed": "a"},
        {"kind": "wave", "mood": 2},
        {"kind": "wave", "entry_id": "abc"},
    ],
)
async def test_invalid_args(radio, args):
    assert await call(radio, error=True, **args) == "invalid_args"
    radio[4].get_radio.assert_not_called()


async def test_refill_and_new_explicit_launch(radio):
    hass, _, _, client, zvuk, _speaker = radio
    zvuk.get_radio.side_effect = [page(42, 43, cursor=2), page(43, 44, 45, 46, 47, cursor=7)]
    await call(radio, kind="track", seed="12")
    assert (await call(radio, "next"))["current_id"] == "43"
    assert (await call(radio, "next"))["current_id"] == "44"
    await ws.ws_play(
        hass,
        client,
        {"id": 3, "pair_id": PAIR_ID, "pt": "track", "content_id": "99", "replace_track_id": "44"},
    )
    client.send_error.assert_not_called()
    assert not (await call(radio, "status"))["active"]


async def test_other_user_cannot_skip_or_replace(radio):
    hass, _, _, client, _, speaker = radio
    await call(radio, kind="wave")
    client.user = SimpleNamespace(
        id="two", permissions=SimpleNamespace(check_entity=lambda *_: False)
    )
    for fn, fields in [
        (ws.ws_command, {"action": "next"}),
        (ws.ws_play, {"pt": "track", "content_id": "99"}),
    ]:
        client.reset_mock()
        await fn(hass, client, {"id": 2, "pair_id": PAIR_ID, **fields})
        assert client.send_error.call_args.args[1] == "unauthorized"
    assert speaker.await_count == 1
    assert (await call(radio, "status", error=True)) == "unauthorized"


async def test_disconnect_during_fetch(radio):
    _, left, *_ = radio

    async def lost(*a, **k):
        left._set_connected(False)
        left._set_connected(True)
        return page(1, 2)

    radio[4].get_radio.side_effect = lost
    await call(radio, kind="wave", error=True)
    radio[5].assert_not_awaited()


async def test_changing_source_stops_radio(radio):
    _, left, right, *_ = radio
    await call(radio, kind="wave")
    for coord in [left, right]:
        coord.track = make_track(track_id=None)
        coord.track.media_source = "BLUETOOTH"
    await tick(left, right)
    assert not (await call(radio, "status"))["active"]


async def test_writer_guard_composition_and_stop(radio):
    from salute_client.sboom.api import _PRE_SEND, validate_before_send
    from sboom_ha.radio import close_radio

    hass, left, _, _, _, speaker = radio
    wrote = []
    checks = []

    async def send(*args):
        with validate_before_send(lambda: checks.append("stereo")):
            close_radio(hass, left)
            _PRE_SEND.get()()
            wrote.append(True)
        return True

    speaker.side_effect = send
    await call(radio, kind="wave", error=True)
    assert checks == ["stereo"]
    assert wrote == []


async def test_start_radio_does_not_start_native_album(radio):
    *_, zvuk, speaker = radio
    zvuk.get_radio.return_value = {"tracks": [{"id": "42", "release_id": "4"}], "cursor": 1}
    await call(radio, kind="wave")
    assert speaker.call_args.args[:2] == ("staros://music?tid=42&pt=track", None)
    assert not any(speaker.call_args.args[2:])


@pytest.fixture
async def single(monkeypatch):
    from time import monotonic

    from sboom_ha.helpers import sber_device_id
    from sboom_ha.radio import close_radio
    from sboom_ha.stereo_player import stereo_registry

    from tests.test_stereo_entities import pair
    from tests.test_stereo_targets import connection

    hass, coord, _ = pair(configured=False)
    coord.track = make_track(playing=False)
    user = SimpleNamespace(id="one", permissions=SimpleNamespace(check_entity=lambda *_: True))
    client = connection()
    client.user = user
    hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=user))
    hass.async_create_task = asyncio.create_task
    hass.data[ZVUK_CLIENT_KEY] = AsyncMock()
    hass.data[ZVUK_CLIENT_KEY].get_radio.return_value = page(101, 102, 103, 104, 105)
    hass.data["entity_registry"] = {
        "d": [
            SimpleNamespace(
                config_entry_id=coord.entry.entry_id,
                unique_id="sboom_ha_" + sber_device_id(coord.entry),
                entity_id="media_player.a",
                device_id="d",
            )
        ]
    }
    stereo_registry(hass).coordinators[coord.entry.entry_id] = coord
    coord.async_request_refresh = AsyncMock()

    async def play(speaker, link):
        coord.track = make_track(
            track_id=link.split("tid=")[1].split("&")[0], position_sec=0, duration_sec=10
        )
        coord.track.received_monotonic = monotonic()
        return True

    native = AsyncMock(side_effect=play)
    monkeypatch.setattr("sboom_ha.coordinator.send_play_deeplink", native)
    yield hass, coord, client, native
    close_radio(hass)


async def start_single(single):
    hass, coord, client, _native = single
    await ws.ws_radio(
        hass, client, {"id": 1, "entry_id": coord.entry.entry_id, "action": "start", "kind": "wave"}
    )
    client.send_error.assert_not_called()
    assert coord.track.track_id == "101"


async def test_single_player_pause_timing_and_unload(single):
    from sboom_ha.radio import affected_radio

    hass, coord, _client, native = single
    await start_single(single)
    coord.client.media_pause = AsyncMock()
    coord.client.media_play = AsyncMock()
    coord.track.position_sec = 8
    await coord.async_execute("pause")
    coord.track.received_monotonic -= 12
    await coord.async_execute("play")
    await asyncio.sleep(0.01)
    assert native.await_count == 1
    assert affected_radio(hass, coord).timer is not None
    await coord.async_stop()
    assert not affected_radio(hass, coord)
    assert not coord.listeners


async def test_single_next_and_stale_stop(single):
    _hass, coord, _client, native = single
    await start_single(single)
    await coord.async_execute("next")
    assert coord.track.track_id == "102"
    await coord.async_execute("prev")
    assert coord.track.track_id == "101"
    coord.track.position_sec = 10
    notify(coord)
    notify(coord)
    await asyncio.sleep(0.01)
    assert native.await_count == 4
    assert coord.track.track_id == "102"


async def test_real_writer_rechecks_stop(single, monkeypatch):
    from salute_client.sboom._deeplink import play_deeplink
    from sboom_ha.radio import affected_radio, close_radio

    hass, coord, _client, _native = single
    await start_single(single)
    monkeypatch.setattr("sboom_ha.coordinator.send_play_deeplink", play_deeplink)
    coord.client._ws = AsyncMock()
    async with coord.client._lock:
        task = asyncio.create_task(coord.async_execute("next"))
        await asyncio.sleep(0)
        assert affected_radio(hass, coord).lock.locked()
        close_radio(hass, coord)
    with pytest.raises(ValueError):
        await task
    coord.client._ws.send.assert_not_awaited()


async def test_resume_click_after_slow_link_does_not_replace_new_selection(radio):
    from sboom_ha.stereo import StereoPlaybackError

    hass, _, _, client, _zvuk, speaker = radio
    await call(radio, kind="wave")

    async def reject(*args):
        raise StereoPlaybackError("stereo_track_changed", "Трек изменился.", {})

    speaker.side_effect = reject
    await ws.ws_play(
        hass,
        client,
        {"id": 3, "pair_id": PAIR_ID, "replace_track_id": "1", "pt": "track", "content_id": "99"},
    )
    assert client.send_error.call_args.args[1] == "stereo_track_changed"
    assert (await call(radio, "status"))["active"]


async def test_prefetch_does_not_delay_available_track(radio):
    _, _, _, _, zvuk, speaker = radio
    prefetch, resume = asyncio.Event(), asyncio.Event()

    async def get_page(cursor, **kwargs):
        if not cursor:
            return page(1, 2, cursor=2)
        prefetch.set()
        await resume.wait()
        return page(3, 4, 5, 6, cursor=6)

    zvuk.get_radio.side_effect = get_page
    await call(radio, kind="wave")
    await asyncio.wait_for(prefetch.wait(), 0.15)
    try:
        assert (await asyncio.wait_for(call(radio, "next"), 0.15))["current_id"] == "2"
        assert speaker.await_count == 2
    finally:
        resume.set()
    await asyncio.sleep(0.01)
    assert (await call(radio, "next"))["current_id"] == "3"


async def test_status_waits_for_current_transition(radio):
    hass, _, _, _client, _, speaker = radio
    await call(radio, kind="wave")
    real = speaker.side_effect
    seen, report = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        await real(*args)
        seen.set()
        await report.wait()
        return True

    speaker.side_effect = delayed
    from sboom_ha.radio import affected_radio

    wave = affected_radio(hass, radio[1])
    changing = asyncio.create_task(wave.move("next"))
    await asyncio.wait_for(seen.wait(), 1)
    checking = asyncio.create_task(call(radio, "status"))
    await asyncio.sleep(0)
    report.set()
    await changing
    assert (await checking)["current_id"] == "43"
