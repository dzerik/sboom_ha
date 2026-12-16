"""Личный Звук. Синтетические ответы, все запросы ограничены MockTransport."""

import json
from contextlib import asynccontextmanager

import httpx
import pytest
from sboom_ha.zvuk_personal import PersonalAuthError, PersonalError, PersonalZvuk

TOKEN = "mock-personal-secret"
USER = {"id": 42, "is_anonymous": False, "token": TOKEN}
PLAYLIST = {
    "id": 67,
    "userId": "42",
    "title": "Свой",
    "isPublic": False,
    "isDeleted": False,
    "trackCount": 3,
    "tracks": [{"id": 8}, {"id": 9}, {"id": 8}],
}


def data(**values):
    return {"data": values}


def body(request):
    return json.loads(request.content)


@asynccontextmanager
async def session(*responses, profile=USER):
    pending = iter([{"result": profile}, *responses])
    calls = []

    def reply(request):
        if "x-auth-token" not in request.headers:
            assert request.url == "https://zvuk.com/api/tiny/profile"
            return httpx.Response(200, json={"result": {"is_anonymous": True}})
        calls.append(request)
        assert request.url.host == "zvuk.com" and request.url.scheme == "https"
        assert request.headers["x-auth-token"] == TOKEN
        assert TOKEN not in str(request.url) and TOKEN.encode() not in request.content
        response = next(pending)
        if isinstance(response, Exception):
            raise response
        if isinstance(response, httpx.Response):
            return response
        return httpx.Response(200, json=response)

    client = PersonalZvuk(TOKEN, transport=httpx.MockTransport(reply))
    try:
        yield client, calls
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "profile",
    [
        USER,
        {"profile": {"id": "42", "is_registered": True}},
        {"id": "42", "profile": USER, "is_registered": True},
    ],
)
async def test_user_id_without_profile_data(profile):
    async with session(profile=profile) as (client, calls):
        assert await client.validate() == "42"
        assert calls[0].url.path == "/api/tiny/profile"


@pytest.mark.parametrize(
    "profile",
    [
        {"is_anonymous": True},
        {"is_registered": False},
        {"profile": {"is_anonymous": True, "token": TOKEN}},
    ],
)
async def test_guest_token_stops_reads_and_writes(profile):
    async with session(profile=profile) as (client, calls):
        with pytest.raises(PersonalAuthError):
            await client.create_playlist("Тест", [])
        assert len(calls) == 1


@pytest.mark.parametrize(
    "profile",
    [
        None,
        {"id": 42},
        {"is_registered": True},
        {**USER, "id": False},
        {**USER, "id": 0},
        {**USER, "id": "-1"},
        {**USER, "profile": []},
        {**USER, "profile": {"id": 34}},
        {**USER, "is_registered": 1},
        {**USER, "profile": {"is_anonymous": True}},
        {**USER, "is_registered": False},
    ],
)
async def test_ambiguous_profile_fails_closed(profile):
    async with session(profile=profile) as (client, calls):
        with pytest.raises(PersonalError) as err:
            await client.collection()
        assert type(err.value) is PersonalError
        assert len(calls) == 1


async def test_profile_cannot_change_identity():
    async with session({"result": {**USER, "id": 21}}) as (client, _):
        assert await client.validate() == "42"
        with pytest.raises(PersonalError):
            await client.validate()


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(302, headers={"location": "https://example.org/" + TOKEN}),
        httpx.Response(418, text=TOKEN),
        httpx.Response(503, text=TOKEN),
        httpx.Response(200, text=TOKEN),
        httpx.ConnectError(TOKEN),
        {"errors": [{"message": TOKEN}], "data": {"playlist": {"create": 67}}},
    ],
)
async def test_failed_write_is_not_replayed_or_logged(response, caplog):
    async with session(response) as (client, calls):
        with pytest.raises(PersonalError) as err:
            await client.create_playlist("Новый", [])
        assert type(err.value) is PersonalError
        assert TOKEN not in repr(err.value) + caplog.text
        assert err.value.__context__ is None
        assert len(calls) == 2


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401),
        {"errors": [{"extensions": {"code": "UNAUTHENTICATED"}}]},
    ],
)
async def test_expired_session(response):
    async with session(response) as (client, _):
        with pytest.raises(PersonalAuthError):
            await client.collection()


async def test_collection_contains_only_ids_and_never_partially_replaces_snapshot():
    rows = {
        "tracks": [{"id": i} for i in range(1, 2004)],
        "playlists": [{"id": "67"}, {"id": 67}],
        "artists": [],
        "releases": [{"id": "23", "token": TOKEN}],
    }
    history = [{"mediaContent": {"id": i}} for i in [3, "3", "2"]] + [{"mediaContent": {}}]
    async with session(
        data(collection=rows, listeningHistory=history),
        data(collection=rows),
        data(collection={**rows, "tracks": [{"id": None}]}, listeningHistory=[]),
        {"errors": [{"message": TOKEN}], **data(collection=rows, listeningHistory=[])},
    ) as (client, calls):
        assert await client.collection() == {
            "tracks": [str(i) for i in range(1, 2001)],
            "playlists": ["67"],
            "artists": [],
            "releases": ["23"],
            "history": ["3", "2"],
        }
        assert "listeningHistory" in body(calls[-1])["query"]
        for _ in range(3):
            with pytest.raises(PersonalError):
                await client.collection()


async def test_personal_wave_filters_hidden_track_and_artist():
    tracks = [
        {"id": 11, "title": "Трек", "release": {"id": 5}, "artists": [{"title": "Группа"}]},
        {"id": 23},
        {"id": 15, "artists": [{"id": 4}]},
        {},
    ]
    async with session(
        data(personalWaveContent=tracks),
        data(hidden_collection={"tracks": [{"id": "23"}], "artists": [{"id": 4}]}),
    ) as (client, calls):
        page = await client.flow()
        assert [t["id"] for t in page["tracks"]] == ["11"]
        assert page["tracks"][0]["artists"] == ["Группа"]
        assert page["tracks"][0]["release_id"] == "5"
        assert "personalWaveContent" in body(calls[1])["query"]
        assert "hidden_collection" in body(calls[2])["query"]


async def test_lyrics_only_text_and_translation():
    lyrics = {"lyrics": "[00:02]Тест", "type": "subtitle", "translation": "Test"}
    async with session({"result": {**lyrics, "token": TOKEN}}, {"result": {}}) as (client, calls):
        assert await client.lyrics("9") == lyrics
        assert calls[-1].url.path == "/api/tiny/lyrics"
        assert calls[-1].url.params["track_id"] == "9"
        assert not (await client.lyrics("10"))["lyrics"]


async def test_personal_suggestions_and_private_playlists():
    other = {**PLAYLIST, "id": "5", "userId": 99, "isPublic": True}
    async with session(
        data(getPlaylists=[{**other, "id": "3"}]),
        data(collection={"playlists": [{"id": 67}, {"id": 5}]}),
        data(getPlaylists=[other, PLAYLIST]),
    ) as (client, calls):
        recommended = await client.recommendations()
        assert recommended["playlists"][0]["id"] == "3"
        assert "3" in body(calls[1])["variables"]["ids"]
        cards = (await client.playlists())["playlists"]
        assert [(p["id"], p["owned"]) for p in cards] == [("67", True), ("5", False)]
        assert all("userId" not in p and "tracks" not in p for p in cards)


@pytest.mark.parametrize("owner", [42, 37, None])
async def test_playlist_keeps_duplicates_and_source_positions(owner):
    async with session(
        data(getPlaylists=[{**PLAYLIST, "userId": owner}]),
        data(getTracks=[{"id": 9, "title": "Другой"}, {"id": "8", "title": "Один"}]),
    ) as (client, _):
        page = await client.playlist("67")
        assert [(t["id"], t["position"]) for t in page["tracks"]] == [("8", 1), ("9", 2), ("8", 3)]
        assert page["owned"] is (owner == 42)
        assert page.get("edit_ids") == (["8", "9", "8"] if owner == 42 else None)
        assert page["next_offset"] is None and page["total"] == 3


async def test_playlist_missing_tracks_and_second_page():
    ids = [{"id": 10}] * 48 + [None, {"id": 13}, {"id": 11}]
    entry = {**PLAYLIST, "tracks": ids, "trackCount": 51}
    async with session(
        data(getPlaylists=[entry]),
        data(getTracks=[{"id": "10"}]),
        data(getPlaylists=[entry]),
        data(getTracks=[{"id": 11}]),
    ) as (client, _):
        page = await client.playlist("67")
        assert len(page["tracks"]) == 48
        assert "edit_ids" not in page and page["next_offset"] == 50
        page = await client.playlist("67", offset=50)
        assert page["tracks"][0]["position"] == 51 and page["next_offset"] is None


@pytest.mark.parametrize(
    "other",
    [
        {"userId": "41"},
        {"userId": None},
        {"isDeleted": True},
        {"id": 68},
        {"userId": True},
    ],
)
@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("rename_playlist", ("Заголовок",)),
        ("add_tracks", (["1"],)),
        ("update_playlist", (["1"],)),
        ("delete_playlist", ()),
    ],
)
async def test_every_existing_playlist_write_checks_ownership(other, method, args):
    async with session(data(getPlaylists=[{**PLAYLIST, **other}])) as (client, calls):
        with pytest.raises(PersonalError):
            await getattr(client, method)("67", *args)
        assert len(calls) == 2
        assert "mutation" not in body(calls[-1])["query"]


async def test_playlist_mutations_preserve_sequence_and_metadata():
    responses = [data(playlist={"create": 67})]
    for field in ("rename", "addItems", "update", "delete"):
        responses.extend([data(getPlaylists=[PLAYLIST]), data(playlist={field: True})])
    async with session(*responses) as (client, calls):
        ids = ["8", "9", "8"]
        assert (await client.create_playlist("Новый", ids))["id"] == "67"
        await client.rename_playlist("67", "Переименованный")
        await client.add_tracks("67", ids)
        await client.update_playlist("67", ids)
        await client.delete_playlist("67")
        create, rename, add, update, delete = [body(call)["variables"] for call in calls[1::2]]
        expected = [{"type": "track", "item_id": i} for i in ids]
        assert create == {"name": "Новый", "items": expected}
        assert rename == {"id": "67", "name": "Переименованный"}
        assert add == {"id": "67", "items": expected}
        assert update == {"id": "67", "isPublic": False, "name": "Свой", "items": expected}
        assert delete == {"id": "67"}


@pytest.mark.parametrize(
    "bad",
    [
        {"trackCount": 4},
        {"isPublic": "true"},
        {"tracks": [None] * 3},
        {"title": None},
    ],
)
async def test_incomplete_playlist_cannot_be_overwritten(bad):
    async with session(data(getPlaylists=[{**PLAYLIST, **bad}])) as (client, calls):
        with pytest.raises(PersonalError):
            await client.update_playlist("67", [])
        assert len(calls) == 2


async def test_bad_values_are_rejected_before_io():
    async with session() as (client, calls):
        for method, args in [
            (client.lyrics, ("https://attacker.invalid/",)),
            (client.playlist, ("67", -1)),
            (client.delete_playlist, (True,)),
            (client.create_playlist, ("  ", [])),
            (client.rename_playlist, ("67", "x" * 101)),
            (client.add_tracks, ("67", ["1"] * 2001)),
            (client.add_tracks, ("67", [])),
            (client.update_playlist, ("67", ["2", None])),
        ]:
            with pytest.raises(PersonalError):
                await method(*args)
        assert not calls


@pytest.mark.parametrize(
    "profile",
    [
        {"is_anonymous": True, "id": None},
        {"is_anonymous": True, "profile": None},
        {"profile": {"is_registered": False, "id": None}},
    ],
)
async def test_guest_may_have_no_user_id(profile):
    async with session(profile=profile) as (client, _):
        with pytest.raises(PersonalAuthError):
            await client.validate()


async def test_session_remains_bound_to_original_user():
    async with session(
        {"result": {**USER, "id": 88}},
        {"result": {**USER, "id": 88}},
        {"result": USER},
    ) as (client, calls):
        assert await client.validate() == "42"
        with pytest.raises(PersonalError):
            await client.validate()
        with pytest.raises(PersonalError):
            await client.delete_playlist("67")
        assert await client.validate() == "42"
        assert all(r.url.path == "/api/tiny/profile" for r in calls)


async def test_temporary_profile_error_then_guest():
    async with session(httpx.Response(418), {"result": {"profile": {"is_anonymous": True}}}) as (
        client,
        _,
    ):
        await client.validate()
        with pytest.raises(PersonalError) as err:
            await client.validate()
        assert type(err.value) is PersonalError
        with pytest.raises(PersonalAuthError):
            await client.collection()


async def test_changed_order_rejected_just_before_write():
    async with session(data(getPlaylists=[PLAYLIST])) as (client, calls):
        with pytest.raises(PersonalError):
            await client.update_playlist("67", ["8"], expected_ids=["8", "8", "9"])
        assert len(calls) == 2


async def test_empty_playlist_is_editable():
    empty = {**PLAYLIST, "tracks": [], "trackCount": 0, "isPublic": True}
    async with session(
        data(getPlaylists=[empty]),
        data(getPlaylists=[empty]),
        data(playlist={"update": True}),
    ) as (client, calls):
        page = await client.playlist("67")
        assert page["tracks"] == page["edit_ids"] == []
        assert page["total"] == 0 and page["next_offset"] is None
        await client.update_playlist("67", ["8"], expected_ids=[])
        assert body(calls[-1])["variables"]["isPublic"] is True


@pytest.mark.parametrize("count", [3, 5])
async def test_unavailable_metadata_disables_editing(count):
    async with session(
        data(getPlaylists=[{**PLAYLIST, "trackCount": count}]), data(getTracks=[{"id": 8}])
    ) as (client, _):
        page = await client.playlist("67")
        assert [t["position"] for t in page["tracks"]] == [1, 3]
        assert page["total"] == count and "edit_ids" not in page


async def test_very_long_playlist_allows_browsing_past_edit_limit():
    long = {**PLAYLIST, "tracks": [{"id": 7}] * 2001, "trackCount": 2001}
    async with session(data(getPlaylists=[long]), data(getTracks=[{"id": 7}])) as (client, _):
        page = await client.playlist("67", offset=2000)
        assert page["tracks"][0]["position"] == 2001
        assert page["next_offset"] is None and "edit_ids" not in page


async def test_library_metadata_uses_same_session_and_preserves_input_order():
    first = {"id": 2, "artists": [{"id": 3, "title": "Группа"}], "release": {"id": 4}}
    cover = {"src": "https://cdn-image.zvuk.com/pic?id=5&size={size}"}
    async with session(
        data(getTracks=[{"id": 3}, first]),
        data(getTracks=[first]),
        data(getArtists=[{"id": 2, "title": "Исполнитель", "image": cover}]),
        data(getReleases=[{"id": 5, "title": "Альбом"}]),
    ) as (client, calls):
        songs = await client.get_tracks(["2", "3", "2"])
        assert [s["id"] for s in songs] == [2, 3, 2]
        assert body(calls[-1])["variables"]["ids"] == ["2", "3"]
        assert songs[0]["album"]["id"] == 4
        assert (await client.get_cards("track", ["2"]))[0]["artists"] == ["Группа"]
        artist = (await client.get_cards("artist", ["2"]))[0]
        assert artist["type"] == "artist" and artist["cover_url"].endswith("size=400x400")
        assert (await client.get_cards("release", ["5"]))[0]["title"] == "Альбом"
        assert len(calls) == 5


async def test_unexpected_and_reflected_secrets_never_returned():
    other = "another-secret"
    rows = [
        {"id": 1, "title": "echo " + TOKEN, "image": {"src": f"/image?token={other}"}},
        {"id": 2, "token": other, "image": {"src": "https://example.net/private"}},
    ]
    async with session(
        data(getArtists=rows),
        {"result": {"lyrics": TOKEN, "type": "lyrics", "translation": {"token": other}}},
    ) as (client, _):
        cards = await client.get_cards("artist", ["1", "2"])
        lyrics = await client.lyrics("3")
        assert all(item["cover_url"] is None for item in cards)
        for secret in (TOKEN, other):
            assert secret not in repr(cards) + repr(lyrics)


async def test_wave_hidden_failure_only_suppresses_non_auth_errors():
    page = data(personalWaveContent=[{"id": 1}])
    async with session(page, httpx.Response(503), page, httpx.Response(401)) as (client, _):
        assert (await client.flow())["tracks"][0]["id"] == "1"
        with pytest.raises(PersonalAuthError):
            await client.flow()


@pytest.mark.parametrize("value", [False, None, 0, {}, "failure"])
async def test_unsuccessful_mutation_is_never_confirmed(value):
    async with session(data(getPlaylists=[PLAYLIST]), data(playlist={"delete": value})) as (
        client,
        calls,
    ):
        with pytest.raises(PersonalError):
            await client.delete_playlist("67")
        assert len(calls) == 3


@pytest.mark.parametrize(
    "target", ["/api/tiny/profile", "https://example.org/", "http://zvuk.com/"]
)
async def test_initialize_private_session_without_token(target):
    calls = []

    def reply(request):
        calls.append(request)
        assert request.url.host == "zvuk.com" and request.url.scheme == "https"
        if len(calls) == 1:
            return httpx.Response(
                307, headers={"location": target, "set-cookie": "session=test; Path=/"}
            )
        if len(calls) == 2:
            return httpx.Response(200, json={"result": {"is_anonymous": True}})
        return httpx.Response(200, json={"result": USER})

    client = PersonalZvuk(TOKEN, transport=httpx.MockTransport(reply))
    try:
        if target.startswith("/"):
            assert await client.validate() == "42"
            assert calls[-1].headers["cookie"] == "session=test"
            assert calls[-1].headers["x-auth-token"] == TOKEN
            assert len(calls) == 3
        else:
            with pytest.raises(PersonalError):
                await client.validate()
            assert len(calls) == 1
        assert all("x-auth-token" not in r.headers for r in calls[:2])
    finally:
        await client.aclose()
