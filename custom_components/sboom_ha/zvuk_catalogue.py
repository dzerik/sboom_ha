"""Запросы к публичному каталогу Звука и разбор частичных ответов GraphQL."""

from __future__ import annotations

import re
from typing import Any

PLAYLIST_LIMIT = 50

# Фрагменты общие для радио, треков плейлиста и страниц исполнителя.
_TRACK = """
fragment Song on Track {
  id title duration explicit hasFlac artists { id title }
  release { id title image { src palette } }
}
"""

_RELEASES = """
fragment Discography on Artist {
  getCursorReleases(limit: 20, cursor: $cursor) {
    page_info { endCursor hasNextPage }
    releases { id title date type image { src palette } }
  }
}
"""

ARTIST = (
    """
query getArtist($ids: [ID!]!, $cursor: String) {
  getArtists(ids: $ids) {
    id title image { src palette }
    genres { name rname }
    relatedArtists(limit: 10) { id title image { src palette } }
    popularTracks(limit: 20) { ...Song }
    ...Discography
  }
}
"""
    + _TRACK
    + _RELEASES
)

DISCOGRAPHY = (
    """
query discography($ids: [ID!]!, $cursor: String) {
  getArtists(ids: $ids) { id ...Discography }
}
"""
    + _RELEASES
)

PLAYLIST = (
    """
query getPlaylists($ids: [ID!]!, $limit: Int!, $offset: Int!) {
  getPlaylists(ids: $ids) {
    id title isPublic trackCount image { src palette }
    tracks(limit: $limit, offset: $offset) { ...Song }
  }
}
"""
    + _TRACK
)

RADIO = (
    """
query radio($id: ID!, $type: RecommenderRadioEntityType!, $cursor: NonNegativeInt!) {
  recommenderRadio(onEntity: {id: $id, type: $type}, first: 25, cursor: $cursor) {
    tracks { ...Song }
  }
}
"""
    + _TRACK
)

WAVE = (
    """
query wave($options: PersonalWaveOptions) {
  personalWaveContent(first: 15, waveSrc: AMAZME, options: $options) { ...Song }
}
"""
    + _TRACK
)

DISCOVER = """
query recommendations {
  dynamicBlockV2(contentType: Music, blockName: DYNAMIC_BLOCK, itemType: [Playlist],
                 segment: UNKNOWN, limit: 12, offset: 0) {
    items { ... on Playlist { id } }
  }
}
"""

# У динамических карточек бывают виртуальные ID без публичного плейлиста.
# Получаем реальные карточки и запасную подборку одним запросом.
PUBLIC_PLAYLISTS = """
query publicPlaylists($ids: [ID!]!) {
  getPlaylists(ids: $ids) { ...Card }
  search(query: "Хиты") { playlists(limit: 12) { items { ...Card } } }
}
fragment Card on Playlist {
  id title isPublic trackCount image { src palette } tracks(limit: 1) { id }
}
"""

QUICK_SEARCH = (
    """
query quickSearch($query: String, $limit: Int) {
  quickSearch(query: $query, limit: $limit) {
    content {
      __typename
      ... on Track { ...Song }
      ... on Artist { id title image { src palette } }
      ... on Release { id title image { src palette } artists { title } }
      ... on Playlist { id title image { src palette } }
    }
  }
}
"""
    + _TRACK
)


def obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def rows(value: Any) -> list:
    return value if isinstance(value, list) else []


def text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def valid_id(value: Any) -> bool:
    return isinstance(value, (str, int)) and bool(re.fullmatch(r"[0-9]{1,20}", str(value)))


def items(value: Any) -> list[dict[str, Any]]:
    """Сохранить порядок и повторы, исключить записи без каталожного id."""
    return [row for row in rows(value) if valid_id(obj(row).get("id"))]


def by_id(value: Any, requested: str) -> dict[str, Any]:
    return next((row for row in items(value) if str(row["id"]) == str(requested)), {})


def duration(value: Any) -> int | float | None:
    if type(value) in (int, float) and 0 <= value < float("inf"):
        return value
    return None


def cover(src: Any) -> str | None:
    """Звук отдаёт аватары плейлистов относительным путём."""
    if not isinstance(src, str) or not src:
        return None
    if src.startswith("/") and not src.startswith("//"):
        src = "https://zvuk.com" + src
    if not src.startswith("https://"):
        return None
    return src.replace("{size}", "400x400")


def artwork(row: dict[str, Any]) -> dict[str, Any]:
    image = obj(row.get("image"))
    colors = image.get("palette")
    parts = colors.split(",") if isinstance(colors, str) else rows(colors)
    palette = [
        part.strip().upper()
        for part in parts
        if isinstance(part, str) and re.fullmatch(r"#[a-fA-F0-9]{6}", part.strip())
    ]
    return {"cover_url": cover(image.get("src")), "palette": palette}


def card(row: dict[str, Any], kind: str) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "type": kind,
        "pt": kind,
        "title": text(row.get("title")),
        **artwork(row),
    }


def playlist_cards(data: dict[str, Any], ids: list[str]) -> list[dict[str, Any]]:
    """Только доступные коллекции с треками, в порядке рекомендаций."""
    recommended = {str(r["id"]): r for r in items(data.get("getPlaylists"))}
    fallback = obj(obj(data.get("search")).get("playlists")).get("items")
    candidates = [recommended[i] for i in ids if i in recommended] + items(fallback)
    playlists = {}
    for row in candidates:
        if row.get("isPublic") is not True or not items(row.get("tracks")):
            continue
        entry = card(row, "playlist")
        count = row.get("trackCount")
        if type(count) is int and count > 0:
            entry["total"] = count
            entry["subtitle"] = f"Плейлист · {count} треков"
        playlists.setdefault(entry["id"], entry)
    return list(playlists.values())[:12]
