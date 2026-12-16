"""Книги и подкасты публичного каталога. Только метаданные, без ссылок на аудио."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import zvuk_catalogue as catalog

if TYPE_CHECKING:
    from .zvuk_client import ZvukClient

_SEARCH = """
query SpokenSearch($term: String!, $limit: Int!) {
  search(query: $term) {
    books(limit: $limit) { items { id title authorNames } }
    podcasts(limit: $limit) { items { id title authors { name } image { src } } }
  }
}
"""
_COVERS = """
query BookCovers($ids: [ID!]!) { getBooks(ids: $ids) { id image { src } } }
"""
_BOOK = """
query BookChapters($ids: [ID!]!) {
  getBooks(ids: $ids) {
    id title image { src } bookAuthors { rname }
    chapters { id title position duration image { src } book { id } }
  }
}
"""
_PODCAST = """
query PodcastEpisodes($ids: [ID!]!) {
  getPodcasts(ids: $ids) {
    id title image { src } authors { name } episodes { id }
  }
}
"""
_EPISODES = """
query Episodes($ids: [ID!]!) {
  getEpisodes(ids: $ids) { id title duration image { src } podcast { id } }
}
"""

_SEARCH_LIMIT = 12
_PAGE_SIZE = 50
_UNAVAILABLE = "Раздел Звука недоступен."
Json = dict[str, Any]


def _card(row: Json, kind: str) -> Json:
    if kind == "book":
        names = row.get("authorNames")
        authors = [names] if isinstance(names, str) else catalog.rows(names)
        if not authors:
            authors = [catalog.obj(a).get("rname") for a in catalog.rows(row.get("bookAuthors"))]
    else:
        authors = [catalog.obj(a).get("name") for a in catalog.rows(row.get("authors"))]
    subtitle = ", ".join(name.strip() for name in authors if catalog.text(name).strip())
    label = "Аудиокнига" if kind == "book" else "Подкаст"
    return {
        "id": str(row["id"]),
        "type": kind,
        "title": catalog.text(row.get("title")) or label,
        "subtitle": subtitle or label,
        **catalog.artwork(row),
    }


async def _search(client: ZvukClient, term: str) -> Json:
    if not 1 <= len(term) <= 200:
        raise ValueError("Введите запрос длиной до 200 символов.")
    data = await client.catalogue(_SEARCH, term=term, limit=_SEARCH_LIMIT)
    search = catalog.obj(data.get("search"))
    result = {"books": [], "podcasts": []}
    available = False
    for kind in ("book", "podcast"):
        rows = catalog.obj(search.get(kind + "s")).get("items")
        if not isinstance(rows, list):
            continue
        available = True
        cards = {}
        for row in catalog.items(rows)[:_SEARCH_LIMIT]:
            cards.setdefault(str(row["id"]), _card(row, kind))
        result[kind + "s"] = list(cards.values())
    if not available:
        raise ValueError(_UNAVAILABLE)

    # В поисковой выдаче книги нет обложки. Запрашиваем их одним пакетом.
    missing = {card["id"]: card for card in result["books"] if not card["cover_url"]}
    if missing:
        covers = await client.catalogue(_COVERS, ids=list(missing))
        for row in catalog.items(covers.get("getBooks")):
            if card := missing.get(str(row["id"])):
                card.update(catalog.artwork(row))
    return result


async def _episodes(client: ZvukClient, page: list) -> list:
    ids = list(dict.fromkeys(str(row["id"]) for row in catalog.items(page)))
    if not ids:
        return []
    data = await client.catalogue(_EPISODES, ids=ids)
    if not isinstance(data.get("getEpisodes"), list):
        raise ValueError(_UNAVAILABLE)
    found = {str(r["id"]): r for r in catalog.items(data["getEpisodes"])}
    # Пустые позиции участвуют в нумерации, порядок ответа getEpisodes произвольный.
    return [found.get(str(catalog.obj(ref).get("id"))) for ref in page]


def _item(row: Json, card: Json, position: int) -> Json:
    book = card["type"] == "book"
    label = "Глава" if book else "Выпуск"
    artwork = catalog.artwork(row)
    return {
        "id": str(row["id"]),
        "type": "chapter" if book else "episode",
        "pt": "podcast",
        "position": position,
        "title": catalog.text(row.get("title")) or f"{label} {position}",
        "subtitle": card["title"],
        "duration": catalog.duration(row.get("duration")),
        "cover_url": artwork["cover_url"] or card["cover_url"],
        "palette": artwork["palette"] or card["palette"],
    }


async def spoken_request(client: ZvukClient, msg: Json) -> Json:
    """Найти книги и подкасты или открыть одну страницу глав либо выпусков."""
    kind = msg.get("action")
    if kind == "spoken_search":
        return await _search(client, catalog.text(msg.get("query")).strip())

    cid = msg.get("content_id")
    offset = msg.get("offset", 0)
    if kind not in ("book", "podcast") or not catalog.valid_id(cid):
        raise ValueError("Нужен идентификатор книги или подкаста.")
    if type(offset) is not int or offset < 0:
        raise ValueError("Некорректное смещение.")

    book = kind == "book"
    data = await client.catalogue(_BOOK if book else _PODCAST, ids=[str(cid)])
    row = catalog.by_id(data.get("getBooks" if book else "getPodcasts"), str(cid))
    entries = row.get("chapters" if book else "episodes")
    if not isinstance(entries, list):
        raise ValueError(_UNAVAILABLE)

    card = _card(row, kind)
    if book and all(type(catalog.obj(t).get("position")) is int for t in entries):
        entries = sorted(entries, key=lambda t: t["position"])
    page = entries[offset : offset + _PAGE_SIZE]
    end = offset + len(page)
    if not book:
        page = await _episodes(client, page)
    items = []
    for pos, entry in enumerate(page, start=offset + 1):
        if not catalog.valid_id(catalog.obj(entry).get("id")):
            continue
        parent = catalog.obj(entry.get(kind))
        if "id" in parent and str(parent["id"]) != card["id"]:
            continue
        items.append(_item(entry, card, pos))
    return {
        **card,
        "items": items,
        "total": len(entries),
        "offset": offset,
        "next_offset": end if end < len(entries) else None,
    }
