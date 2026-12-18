"""Публичный каталог Звука и разбор ссылок без подключения к колонке."""

import asyncio
import json

import httpx
import pytest
import respx
from python_zvuk import zvuk_client as zvuk

IMAGE = {"src": "/static/avatar/a.png", "palette": "#aABbcc,#111111,bad,#abc1234,#00ff00"}
PALETTE = ["#AABBCC", "#111111", "#00FF00"]


def song(number):
    return {
        "id": str(number),
        "title": f"Трек {number}",
        "duration": 120,
        "artists": [{"id": "25", "title": "Artist"}],
        "release": {"id": "9", "title": "R", "image": IMAGE},
    }


@pytest.fixture
async def client():
    client = zvuk.ZvukClient()
    try:
        yield client
    finally:
        await client.aclose()


@pytest.fixture
def graph():
    with respx.mock as router:
        router.get(zvuk.PROFILE_URL).respond(200, json={"result": {"token": "guest"}})
        yield router.post(zvuk.GRAPHQL_URL)


def response(**data):
    return httpx.Response(200, json={"data": data})


async def test_tracks_restore_id_order_repetitions_and_colors(client, graph):
    graph.mock(return_value=response(getTracks=[song(1), None, {}, song(2), song(99)]))
    rows = await client.get_tracks(["2", "1", "3", "2"])
    assert [row["id"] for row in rows] == ["2", "1", "2"]
    assert rows[0]["palette"] == PALETTE
    assert rows[0]["cover_url"] == "https://zvuk.com/static/avatar/a.png"


async def test_bad_optional_track_fields_do_not_discard_neighbors(client, graph):
    graph.mock(
        return_value=response(
            getTracks=[
                {"id": "1", "release": [], "artists": 3, "duration": {}},
                {"id": "2", "release": {"image": "wrong"}},
                song(3),
            ]
        )
    )
    rows = await client.get_tracks(["1", "2", "3"])
    assert rows[0]["artists"] == [] and rows[0]["duration"] is None
    assert rows[1]["palette"] == []
    assert rows[2]["title"] == "Трек 3"


async def test_playlist_thirty_tracks_on_one_page_in_source_order(client, graph):
    rows = [song(i) for i in range(30, 0, -1)]
    graph.mock(
        return_value=response(
            getPlaylists=[
                {
                    "id": "45",
                    "title": "Лучшее",
                    "isPublic": True,
                    "image": IMAGE,
                    "trackCount": 30,
                    "tracks": rows,
                }
            ]
        )
    )
    page = await client.get_playlist("45")
    assert page["title"] == "Лучшее" and page["palette"] == PALETTE
    assert page["total"] == 30 and page["offset"] == 0 and page["next_offset"] is None
    assert [t["id"] for t in page["tracks"]] == [str(i) for i in range(30, 0, -1)]
    assert page["tracks"][0]["artists"] == ["Artist"]
    assert page["tracks"][0]["palette"] == PALETTE


async def test_playlist_offset_counts_slots_even_when_provider_omits_tracks(client, graph):
    page = {"id": "42", "isPublic": True, "trackCount": 123, "tracks": [None, song(8), song(8)]}
    graph.mock(
        side_effect=[response(getPlaylists=[page]), response(getPlaylists=[{**page, "tracks": []}])]
    )
    first = await client.get_playlist("42", offset=50)
    assert [t["id"] for t in first["tracks"]] == ["8", "8"]
    assert first["next_offset"] == 100
    last = await client.get_playlist("42", first["next_offset"])
    assert json.loads(graph.calls.last.request.content)["variables"]["offset"] == 100
    assert last["tracks"] == [] and last["next_offset"] is None


@pytest.mark.parametrize(
    "bad", [None, 42, [None], [{"id": "42", "isPublic": False}], [{"id": "72", "isPublic": True}]]
)
async def test_unavailable_or_wrong_playlist_never_opens(client, graph, bad):
    graph.mock(return_value=response(getPlaylists=bad))
    assert await client.get_playlist("42") is None


async def test_artist_genres_related_and_first_release_page(client, graph):
    graph.mock(
        return_value=response(
            getArtists=[
                {
                    "id": "1",
                    "title": "A",
                    "image": IMAGE,
                    "genres": [None, {"name": "Rock", "rname": "Рок"}, {"name": "Jazz"}],
                    "relatedArtists": [None, {"id": "7", "title": "Other", "image": IMAGE}],
                    "popularTracks": [song(8), {"id": False}],
                    "getCursorReleases": {
                        "page_info": {"hasNextPage": True, "endCursor": "next"},
                        "releases": [
                            None,
                            {"id": "8", "title": "Record", "date": "2003-10-12", "image": IMAGE},
                        ],
                    },
                }
            ]
        )
    )
    artist = await client.get_artist("1")
    assert artist["palette"] == artist["tracks"][0]["palette"] == PALETTE
    assert artist["genres"] == ["Рок", "Jazz"]
    assert [a["id"] for a in artist["related_artists"]] == ["7"]
    assert artist["related_artists"][0]["pt"] == "artist"
    assert artist["releases"][0]["subtitle"] == "Album · 2003"
    assert artist["cursor"] == "next"


@pytest.mark.parametrize(
    ("rows", "cursor"), [([{"id": "3"}], "current"), ([], "next"), (None, "next")]
)
async def test_discography_terminal_pages_do_not_loop(client, graph, rows, cursor):
    graph.mock(
        return_value=response(
            getArtists=[
                {
                    "id": "9",
                    "getCursorReleases": {
                        "page_info": {"hasNextPage": True, "endCursor": cursor},
                        "releases": rows,
                    },
                }
            ]
        )
    )
    page = await client.get_discography("9", "current")
    assert json.loads(graph.calls.last.request.content)["variables"]["cursor"] == "current"
    assert len(page["releases"]) == int(bool(rows))
    assert page["cursor"] is None


async def test_release_tracks_inherit_palette_with_malformed_artists(client, graph):
    graph.mock(
        return_value=response(
            getReleases=[
                {
                    "id": "9",
                    "image": IMAGE,
                    "artists": [{"id": "8", "title": []}, None],
                    "tracks": [{}, {"id": 2, "artists": 47}],
                }
            ]
        )
    )
    album = await client.get_release("9")
    assert album["palette"] == album["tracks"][0]["palette"] == PALETTE
    assert album["artist"] == ""


@pytest.mark.parametrize("kind", ["artist", "track"])
async def test_radio_continues_offset_despite_repeated_cursor(client, graph, kind):
    graph.mock(
        return_value=response(recommenderRadio={"tracks": [None, song(21), song(22)], "cursor": 3})
    )
    radio = await client.get_radio(kind, "8", 3, 0.5, 0.5, None)
    variables = json.loads(graph.calls.last.request.content)["variables"]
    assert variables["cursor"] == 3 and variables["type"] == kind.upper()
    assert variables["id"] == "8"
    assert radio["cursor"] == 6
    assert [t["id"] for t in radio["tracks"]] == ["21", "22"]


async def test_wave_preserves_zero_popularity_and_axes(client, graph):
    graph.mock(return_value=response(personalWaveContent=[song(4)]))
    radio = await client.get_radio("wave", "", 0, 0.75, 0.25, 0)
    variables = json.loads(graph.calls.last.request.content)["variables"]
    assert variables["options"] == {"mood": "energy:0.25,fun:0.75", "popular": 0}
    assert radio["tracks"][0]["id"] == "4" and radio["cursor"] == 1


async def test_empty_radio_never_moves_cursor(client, graph):
    graph.mock(return_value=response(recommenderRadio={"tracks": 42, "cursor": 2}))
    assert await client.get_radio("artist", "1", 7) == {"cursor": 7, "tracks": []}


async def test_discover_skips_placeholders_private_and_empty_lists(client, graph):
    valid = {
        "id": "99",
        "title": "Mix",
        "isPublic": True,
        "trackCount": 1,
        "tracks": [{"id": "1"}],
        "image": IMAGE,
    }
    graph.mock(
        side_effect=[
            response(dynamicBlockV2={"items": [{"id": "5"}, {"id": "6"}]}),
            response(
                getPlaylists=[None, {**valid, "id": "6", "isPublic": False}],
                search={
                    "playlists": {"items": [None, valid, {**valid, "id": "7", "tracks": []}, valid]}
                },
            ),
        ]
    )
    result = await client.get_discover()
    assert [row["id"] for row in result["playlists"]] == ["99"]
    assert result["playlists"][0]["palette"] == PALETTE


async def test_quick_search_preserves_first_suggestion_and_album_palette(client, graph):
    graph.mock(
        return_value=response(
            quickSearch={
                "content": [
                    None,
                    {"__typename": "Track", **song(12)},
                    {"__typename": "Artist", "id": "23", "title": "Band"},
                ]
            }
        )
    )
    hints = await client.quick_search(" rock ")
    assert hints["best"] == {"type": "track", "id": "12"}
    assert hints["tracks"][0]["palette"] == PALETTE
    assert hints["artists"][0]["title"] == "Band"


async def test_search_adds_palette_from_graphql_to_rest_item(client, graph):
    respx.get(zvuk.SEARCH_URL).respond(
        200, json={"result": {"search": {"tracks": {"items": [{"id": "1", "title": "REST"}]}}}}
    )
    graph.mock(return_value=response(search={"tracks": {"items": [song(1)]}}))
    track = (await client.search("test"))["tracks"][0]
    assert track["palette"] == PALETTE and track["title"] == "REST"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("zvukapp://track/65", ("track", "tid", "65")),
        ("zvuk://open/artist/65?from=app", ("artist", "pid", "65")),
        ("zvuk.com/album/65/", ("release", "pid", "65")),
        ("https://zvk.onelink.me/x?action_name=open-playlist&id=65", ("playlist", "pid", "65")),
        ("https://share.zvuk.com/x?af_dp=zvukapp%3A%2F%2Ftrack%2F65", ("track", "tid", "65")),
    ],
)
async def test_local_link_never_contacts_network(client, url, expected):
    with respx.mock:
        assert await client.resolve_link(url) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "https://evilzvuk.com/track/1",
        "https://elsewhere.test/?url=https://zvuk.com/track/1",
        "https://zvuk.com/track/123abc",
        "https://share.zvuk.com@127.0.0.1/x",
        "https://share.zvuk.com:8080/x",
        "https://u@share.zvuk.com/x",
        "https://zvk.onelink.me.evil.tld/x",
        "https://[broken",
        "http://share.zvuk.com/x",
        "https://other.onelink.me/x",
    ],
)
async def test_reject_unsafe_links_before_network(client, bad):
    with respx.mock:
        assert await client.resolve_link(bad) is None


async def test_every_redirect_is_checked_and_private_target_never_requested(client):
    with respx.mock as router:
        router.get("https://share.zvuk.com/x").respond(
            302, headers={"Location": "https://zvk.onelink.me/y"}
        )
        router.get("https://zvk.onelink.me/y").respond(
            307, headers={"Location": "//127.0.0.1/track/1"}
        )
        assert await client.resolve_link("https://share.zvuk.com/x") is None


async def test_redirect_isolated_from_catalogue_cookies_and_headers(client):
    with respx.mock as router:
        router.get(zvuk.PROFILE_URL).respond(
            200,
            headers={"Set-Cookie": "id=guest; Domain=zvuk.com; Path=/"},
            json={"result": {"token": "guest"}},
        )
        await client.get_token()
        first = router.get("https://share.zvuk.com/x").respond(
            302, headers={"Location": "/y", "Set-Cookie": "tracking=1"}
        )
        second = router.get("https://share.zvuk.com/y").respond(
            302, headers={"Location": "https://zvuk.com/track/77"}
        )
        assert await client.resolve_link("https://share.zvuk.com/x") == ("track", "tid", "77")
        for route in [first, second]:
            assert not {"authorization", "x-auth-token", "cookie"}.intersection(
                route.calls.last.request.headers
            )


async def test_link_loop_is_bounded(client):
    with respx.mock as router:
        loop = router.get("https://share.zvuk.com/x").respond(301, headers={"Location": "/x"})
        assert await client.resolve_link("https://share.zvuk.com/x") is None
        assert loop.call_count == 1


async def test_discovery_has_a_total_deadline(client, graph, monkeypatch):
    async def hang(request):
        await asyncio.sleep(10)

    monkeypatch.setattr(zvuk, "_REQUEST_TIMEOUT", 0.03)
    graph.mock(side_effect=hang)
    assert await asyncio.wait_for(client.get_discover(), 0.25) == {"playlists": []}


@pytest.mark.parametrize(("release_id", "expected"), [(37, "37"), ("abc", None), (None, None)])
async def test_radio_release_id_is_numeric_or_null(client, graph, release_id, expected):
    track = {**song(3), "release": {"id": release_id}}
    graph.mock(return_value=response(recommenderRadio={"tracks": [track]}))
    radio = await client.get_radio("track", "1")
    assert radio["tracks"][0]["release_id"] == expected


async def test_real_shortener_location_can_contain_space_in_tracking_query(client):
    with respx.mock as router:
        router.get("https://share.zvuk.com/cLQ0/x").respond(
            301, headers={"Location": "https://zvuk.com/track/66?af_channel=Web player&pid=social"}
        )
        assert await client.resolve_link("https://share.zvuk.com/cLQ0/x") == ("track", "tid", "66")


async def test_bad_best_result_cannot_hide_a_playable_match(client, graph):
    respx.get(zvuk.SEARCH_URL).respond(
        200,
        json={
            "result": {
                "search": {
                    "best_item": {"id": "not-an-id", "doc_type": "playlist"},
                    "playlists": {"items": [{"id": "bad"}, {"id": "34", "title": "Valid"}]},
                }
            }
        },
    )
    graph.mock(return_value=response(search={}))
    assert await client.search_first_deeplink("albums") == "staros://music?pid=34&pt=playlist"


async def test_track_batch_retains_first_page_if_next_page_is_malformed(client, graph):
    first_page = [song(i) for i in range(50, 0, -1)]
    graph.mock(side_effect=[response(getTracks=first_page), httpx.Response(200, json=["bad"])])
    rows = await client.get_tracks([str(i) for i in range(1, 52)])
    assert [row["id"] for row in rows] == [str(i) for i in range(1, 51)]
