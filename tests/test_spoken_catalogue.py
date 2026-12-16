"""Метаданные книг и подкастов на подменённых публичных ответах."""

from unittest.mock import create_autospec

import pytest
from sboom_ha.spoken_catalogue import spoken_request
from sboom_ha.zvuk_client import ZvukClient

BOOK = {"action": "book", "content_id": "17"}
PODCAST = {"action": "podcast", "content_id": "23"}
IMG = {"src": "https://cdn-image.zvuk.com/cover/{size}"}


def guest(*responses):
    client = create_autospec(ZvukClient, instance=True, spec_set=True)
    client.catalogue.side_effect = responses
    return client


async def test_guest_search_and_optional_book_covers():
    search = {
        "books": {
            "items": [
                {"id": 17, "title": "Сборник", "authorNames": ["Иванов", None, "Петров"]},
                {"id": "17", "title": "Дубликат"},
                {"id": 18, "title": "Повесть", "authorNames": "Сидоров"},
                {"id": "javascript:1"},
                None,
            ]
        },
        "podcasts": {
            "items": [
                {"id": "23", "title": "Наука", "authors": [{}, {"name": "Ведущий"}], "image": IMG},
                {"id": []},
            ]
        },
    }
    client = guest({"search": search}, {"getBooks": [{"id": "17", "image": IMG}]})
    result = await spoken_request(client, {"action": "spoken_search", "query": "  чтение  "})
    assert [b["id"] for b in result["books"]] == ["17", "18"]
    assert result["books"][0]["subtitle"] == "Иванов, Петров"
    assert result["books"][0]["cover_url"].endswith("400x400")
    assert result["books"][1]["cover_url"] is None
    assert result["podcasts"][0]["subtitle"] == "Ведущий"
    assert result["podcasts"][0]["type"] == "podcast"
    search_call, covers_call = client.catalogue.await_args_list
    assert "чтение" not in search_call.args[0]
    assert "чтение" in search_call.kwargs.values()
    assert covers_call.kwargs["ids"] == ["17", "18"]


async def test_partial_search_keeps_available_section():
    client = guest(
        {"search": {"books": None, "podcasts": {"items": [{"id": 12, "title": "История"}]}}}
    )
    result = await spoken_request(client, {"action": "spoken_search", "query": "история"})
    assert result["books"] == []
    assert result["podcasts"][0]["id"] == "12"
    assert client.catalogue.await_count == 1


async def test_book_chapters_have_source_position_and_safe_media_ids():
    client = guest(
        {
            "getBooks": [
                {
                    "id": 17,
                    "title": "Роман",
                    "bookAuthors": [{"rname": "Автор"}],
                    "image": IMG,
                    "chapters": [
                        {"id": "111", "position": 3, "duration": 211, "book": {"id": "17"}},
                        {
                            "id": "102",
                            "title": "Начало",
                            "position": 1,
                            "duration": 50.5,
                            "stream": "private",
                        },
                        {
                            "id": "105",
                            "title": "Глава другой книги",
                            "position": 2,
                            "book": {"id": "33"},
                        },
                    ],
                }
            ]
        }
    )
    page = await spoken_request(client, BOOK)
    assert page["id"] == "17" and page["subtitle"] == "Автор"
    assert [item["id"] for item in page["items"]] == ["102", "111"]
    assert [item["position"] for item in page["items"]] == [1, 3]
    assert page["items"][0]["duration"] == 50.5
    assert page["items"][1]["title"] == "Глава 3"
    assert page["items"][1]["cover_url"] == page["cover_url"]
    assert all(t["pt"] == "podcast" and t["type"] == "chapter" for t in page["items"])
    assert "private" not in repr(page)
    assert "stream" not in client.catalogue.await_args.args[0].lower()


async def test_book_page_does_not_shift_after_incomplete_chapter():
    chapters = [{"id": i + 100} for i in range(51)]
    chapters[1] = None
    data = {"getBooks": [{"id": "17", "title": "Книга", "chapters": chapters}]}
    client = guest(data, data)
    first = await spoken_request(client, BOOK)
    assert first["next_offset"] == 50 and len(first["items"]) == 49
    second = await spoken_request(client, {**BOOK, "offset": first["next_offset"]})
    assert second["total"] == 51 and second["next_offset"] is None
    assert second["items"][0]["id"] == "150" and second["items"][0]["position"] == 51


async def test_podcast_page_fetches_only_required_episode_ids_and_keeps_source_order():
    ids = [{"id": x} for x in range(1, 51)] + [
        {"id": "71"},
        {"id": "72"},
        {"id": "73"},
        {"id": "74"},
        {},
        {"id": "71"},
    ]
    info = {"getPodcasts": [{"id": 23, "title": "Серия", "image": IMG, "episodes": ids}]}
    details = {
        "getEpisodes": [
            {"id": 73, "duration": -10, "title": "Дальше", "podcast": {"id": "23"}},
            {"id": 74, "title": "Другой подкаст", "podcast": {"id": "99"}},
            {"id": 71, "duration": 250, "title": "Сначала", "image": {"src": "http://bad"}},
        ]
    }
    client = guest(info, details)
    page = await spoken_request(client, {**PODCAST, "offset": 50})
    assert client.catalogue.await_args.kwargs["ids"] == ["71", "72", "73", "74"]
    assert [t["position"] for t in page["items"]] == [51, 53, 56]
    assert [t["title"] for t in page["items"]] == ["Сначала", "Дальше", "Сначала"]
    assert page["items"][0]["cover_url"] == page["cover_url"]
    assert page["items"][1]["duration"] is None
    assert all(t["pt"] == "podcast" and t["type"] == "episode" for t in page["items"])
    assert page["next_offset"] is None


async def test_empty_podcast_is_not_an_error():
    client = guest({"getPodcasts": [{"id": "23", "title": "Новинка", "episodes": []}]})
    page = await spoken_request(client, PODCAST)
    assert page["items"] == [] and page["next_offset"] is None
    assert client.catalogue.await_count == 1


@pytest.mark.parametrize(
    "msg",
    [
        {"action": "spoken_search", "query": ""},
        {"action": "spoken_search", "query": None},
        {"action": "spoken_search", "query": "x" * 201},
        {"action": "unsupported"},
        {**BOOK, "content_id": "23?bad"},
        {**PODCAST, "content_id": False},
        {**BOOK, "offset": -1},
        {**PODCAST, "offset": True},
    ],
)
async def test_invalid_args_before_network(msg):
    client = guest()
    with pytest.raises(ValueError):
        await spoken_request(client, msg)
    client.catalogue.assert_not_called()


@pytest.mark.parametrize(
    ("msg", "data"),
    [
        (BOOK, {}),
        (BOOK, {"getBooks": [{"id": "17", "chapters": None}]}),
        (PODCAST, {"getPodcasts": [{"id": 24, "episodes": []}]}),
        ({"action": "spoken_search", "query": "тест"}, {"search": None}),
    ],
)
async def test_unavailable_section_is_distinct_from_empty_result(msg, data):
    with pytest.raises(ValueError):
        await spoken_request(guest(data), msg)


async def test_failed_cover_request_keeps_book_search_results():
    client = guest({"search": {"books": {"items": [{"id": 101, "title": "Стихи"}]}}}, {})
    result = await spoken_request(client, {"action": "spoken_search", "query": "стихи"})
    assert result["books"][0]["id"] == "101"
    assert result["books"][0]["cover_url"] is None
    assert result["podcasts"] == []


async def test_missing_episodes_do_not_skip_the_next_page():
    info = {"getPodcasts": [{"id": 23, "episodes": [{"id": i + 1} for i in range(51)]}]}
    client = guest(info, {"getEpisodes": [{"id": 50}]}, info, {"getEpisodes": [{"id": 51}]})
    page = await spoken_request(client, PODCAST)
    assert page["items"][0]["position"] == 50 and page["next_offset"] == 50
    last = await spoken_request(client, {**PODCAST, "offset": page["next_offset"]})
    assert last["items"][0]["position"] == 51 and last["next_offset"] is None
    assert client.catalogue.await_args.kwargs["ids"] == ["51"]
