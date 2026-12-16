"""Профиль, коллекция и подкасты Звука на локальных ответах MockTransport."""

import httpx
import pytest
from sboom_ha.zvuk_personal import PersonalAuthError, PersonalError

from .test_zvuk_personal import PLAYLIST, TOKEN, USER, body, data, session


@pytest.mark.parametrize("nested", [False, True])
async def test_profile_only_caches_display_fields(nested):
    profile = {
        **USER,
        "name": "Иван Петров",
        "username": "hidden@example.org",
        "email": "hidden@example.org",
        "phone": "+123456789",
        "registered": 1704067200000 if nested else 1704067200,
        "image": {"src": "/static/avatar/a7.webp"},
        "allow_explicit": False,
        "is_active": True,
        "subscription": {"title": TOKEN},
        "external_profile": {"id": 123, "name": "Другой"},
    }
    async with session(profile={"profile": profile} if nested else profile) as (client, calls):
        assert await client.validate() == "42"
        card = await client.profile()
        assert card == {
            "name": "Иван Петров",
            "registered": "2024-01-01",
            "avatar_url": "https://zvuk.com/static/avatar/a7.webp",
            "allow_explicit": False,
            "is_active": True,
        }
        card["name"] = "Изменено"
        assert (await client.profile())["name"] == "Иван Петров"
        assert len(calls) == 1


@pytest.mark.parametrize(
    ("name", "avatar"),
    [
        ("hidden@example.org", "https://zvuk.com/api/tiny/profile"),
        ("+7 (900) 000-00-00", "https://cdn-image.zvuk.com/avatar/x.png?auth=bad"),
        ("Телефон 800 600-30-10", "https://zvuk.com/static/../private.png"),
        ("42", "https://cdn-image.zvuk.com/42.png"),
        ("@id", "https://cdn-image.zvuk.com/user-42.png"),
        (None, "https://example.org/avatar/abc.jpg"),
        ({"hidden": "private"}, "https://cdn-image.zvuk.com@other.example/avatar/x.jpg"),
        ("Моё имя " + TOKEN, "https://cdn-image.zvuk.com/avatar/" + TOKEN + ".png"),
        ("<img src=x>", "https://zvuk.com/static/private/x.jpg"),
        ("@private", "http://cdn-image.zvuk.com/avatar/x.jpg"),
    ],
)
async def test_profile_does_not_expose_contacts_secrets_or_invalid_values(name, avatar):
    row = {
        **USER,
        "name": name,
        "image": {"src": avatar},
        "username": "private@example.org",
        "registered": 10**30,
        "allow_explicit": 1,
        "is_active": "true",
    }
    async with session(profile=row) as (client, _):
        assert all(value is None for value in (await client.profile()).values())


async def test_profile_cannot_echo_a_replacement_token():
    profile = {
        "token": "another",
        "profile": {**USER, "name": "another", "image": {"src": "/static/avatar/another.png"}},
    }
    async with session(profile=profile) as (client, _):
        card = await client.profile()
        assert card["name"] is None and card["avatar_url"] is None


async def test_expired_session_cannot_return_cached_profile():
    async with session(
        httpx.Response(401), {"result": {"is_anonymous": True}}, profile={**USER, "name": "Анна"}
    ) as (client, _):
        assert (await client.profile())["name"] == "Анна"
        with pytest.raises(PersonalAuthError):
            await client.social_counts()
        with pytest.raises(PersonalAuthError):
            await client.profile()


@pytest.mark.parametrize(
    ("owner", "likes", "following", "expected"),
    [(42, 0, 7, (0, 7)), ("42", 6, 0, (6, 0)), (33, 5, 6, (None, 6)), (42, True, -5, (None, None))],
)
async def test_social_counts_use_verified_owner(owner, likes, following, expected):
    response = data(
        profiles=[{"id": owner, "collectionItemData": {"likesCount": likes}}],
        follows={"followings": {"count": following, "items": [TOKEN]}},
    )
    async with session(response) as (client, calls):
        assert await client.social_counts() == {"followers": expected[0], "following": expected[1]}
        request = body(calls[1])
        assert request["variables"] == {"id": "42"}
        assert "profiles(ids: [$id])" in request["query"] and "itemId: $id" in request["query"]


async def test_history_keeps_repeated_plays_from_the_last_hundred_entries():
    history = [
        {"mediaContent": {"id": 7}},
        {"mediaContent": {"__typename": "Episode", "id": 13}},
        {"mediaContent": {"id": "11"}},
        {"mediaContent": None},
    ] + [{"mediaContent": {"id": "7"}}] * 100
    async with session(data(listeningHistory=history)) as (client, calls):
        assert await client.listening_history() == ["7", "11"] + ["7"] * 96
        query = body(calls[1])["query"]
        assert "limit: 100" in query and "... on Track { id }" in query


async def test_hidden_uses_only_track_and_artist_ids():
    hidden = {
        "tracks": [{"id": 2}, {"id": "3"}, {"id": 2}],
        "artists": [{"id": "7", "title": TOKEN}],
        "profiles": [{"id": 42}],
    }
    async with session(data(hidden_collection=hidden)) as (client, _):
        assert await client.hidden() == {"tracks": ["2", "3"], "artists": ["7"]}


@pytest.mark.parametrize(
    ("method", "group", "kinds"),
    [
        ("set_collection", "collection", ["artist", "release", "track", "playlist", "podcast"]),
        ("set_hidden", "hidden_collection", ["artist", "track"]),
    ],
)
@pytest.mark.parametrize(("enabled", "field"), [(True, "addItem"), (False, "removeItem")])
async def test_item_changes_are_single_typed_writes(method, group, kinds, enabled, field):
    async with session(*[data(**{group: {field: True}})] * len(kinds)) as (client, calls):
        for kind in kinds:
            await getattr(client, method)(kind, "94", enabled)
            operation = body(calls[-1])
            assert f"{group} {{ {field}(" in operation["query"]
            assert operation["variables"] == {"id": "94", "type": kind}
        assert len(calls) == 1 + len(kinds)


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("set_collection", ("profile", "7", True)),
        ("set_collection", ("track", "0", True)),
        ("set_collection", ("track", "7", "false")),
        ("set_hidden", ("playlist", "7", True)),
        ("set_hidden", ("artist", "7 bad", True)),
        ("set_hidden", ("track", "7", 1)),
        ("set_playlist_public", ("7", None)),
        ("set_playlist_public", (True, False)),
    ],
)
async def test_invalid_mutations_do_not_contact_zvuk(method, args):
    async with session() as (client, calls):
        with pytest.raises(PersonalError):
            await getattr(client, method)(*args)
        assert not calls


@pytest.mark.parametrize(
    "reply",
    [
        data(collection={"addItem": False}),
        data(collection={"addItem": 1}),
        data(hidden_collection={"addItem": True}),
        {"errors": [{"message": TOKEN}], **data(collection={"addItem": True})},
        httpx.ReadTimeout(TOKEN),
    ],
)
async def test_mutation_must_be_confirmed_and_is_not_replayed(reply):
    async with session(reply) as (client, calls):
        with pytest.raises(PersonalError) as error:
            await client.set_collection("track", "8", True)
        assert TOKEN not in str(error.value)
        assert len(calls) == 2


@pytest.mark.parametrize(
    "changes",
    [{"userId": 81}, {"id": "11"}, {"isDeleted": True}, {"isDeleted": None}, {"isPublic": 0}],
)
async def test_invalid_visibility_change_stops_after_safe_read(changes):
    async with session(data(getPlaylists=[{**PLAYLIST, **changes}])) as (client, calls):
        with pytest.raises(PersonalError):
            await client.set_playlist_public("67", True)
        assert len(calls) == 2 and "mutation" not in body(calls[-1])["query"]


@pytest.mark.parametrize("enabled", [False, True])
async def test_visibility_uses_own_playlist_only_and_no_content_overwrite(enabled):
    before = {**PLAYLIST, "isPublic": not enabled, "tracks": [], "trackCount": 0}
    after = {**before, "isPublic": enabled}
    async with session(
        data(getPlaylists=[before]),
        data(getPlaylists=[before]),
        data(playlist={"setPublic": True}),
        data(getPlaylists=[after]),
    ) as (client, calls):
        assert (await client.playlist("67"))["is_public"] is not enabled
        await client.set_playlist_public("67", enabled)
        await client.set_playlist_public("67", enabled)
        assert len(calls) == 5
        mutation = body(calls[3])
        assert "setPublic(" in mutation["query"]
        assert mutation["variables"] == {"id": "67", "isPublic": enabled}


async def test_podcast_pages_are_projected_to_safe_cards():
    row = {
        "id": 10,
        "title": "Подкаст",
        "authors": [{"name": "Аня"}, None, {"name": "Юля"}],
        "image": {"src": "https://cdn-image.zvuk.com/pic?id=7"},
        "extra": TOKEN,
    }
    page = {"items": [row, {"id": None}], "page": {"hasNextPage": True, "endCursor": "next"}}
    end = {"items": [{"id": "11", "image": {"src": "https://other.example/x.png"}}]}
    async with session(
        data(paginatedCollection={"podcasts": page}), data(paginatedCollection={"podcasts": end})
    ) as (client, calls):
        result = await client.podcasts()
        assert result["podcasts"] == [
            {
                "id": "10",
                "title": "Подкаст",
                "subtitle": "Аня, Юля",
                "cover_url": row["image"]["src"],
            },
            {"id": "11", "title": "Подкаст", "subtitle": "", "cover_url": None},
        ]
        assert body(calls[2])["variables"]["cursor"] == "next"


async def test_podcast_repeated_cursor_stops_pagination():
    page = {"items": [{"id": "7"}], "page": {"hasNextPage": True, "endCursor": "a"}}
    response = data(paginatedCollection={"podcasts": page})
    async with session(response, response) as (client, calls):
        with pytest.raises(PersonalError):
            await client.podcasts()
        assert len(calls) == 3


async def test_play_state_hydrates_only_listened_episodes_in_source_order():
    states = {"episodes": [7, "8", None, {"id": 9}, 7, TOKEN], "chapters": [81]}
    details = [
        {"id": 9, "title": "Далее", "duration": -1},
        {"id": 171, "title": "Посторонний"},
        {"id": "7", "title": "Старт", "podcast": {"title": "Наука"}, "duration": 120},
    ]
    async with session(data(getPlayState=states), data(getEpisodes=details)) as (client, calls):
        result = await client.listened_episodes()
        assert result["episodes"] == [
            {
                "id": "7",
                "title": "Старт",
                "subtitle": "Наука",
                "duration": 120,
                "position": None,
                "pt": "podcast",
            },
            {
                "id": "9",
                "title": "Далее",
                "subtitle": "",
                "duration": None,
                "position": None,
                "pt": "podcast",
            },
        ]
        assert body(calls[2])["variables"] == {"ids": ["7", "8", "9"]}


async def test_empty_episode_list_does_not_request_metadata():
    async with session(data(getPlayState={"episodes": []})) as (client, calls):
        assert await client.listened_episodes() == {"episodes": []}
        assert len(calls) == 2
