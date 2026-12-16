"""Асинхронный клиент Sber Звук (zvuk.com) на httpx.

Публичный анонимный API веб-плеера Звука. Токен добывается лениво через
`/api/tiny/profile` (анонимный, привязан к cookie), затем передаётся в
GraphQL-запросы заголовком `X-Auth-Token`. Anti-bot защита (307-редирект +
cookie `spid`) обходится общим cookie-jar внутри `httpx.AsyncClient` и
браузерным User-Agent.

Клиент standalone — НЕ импортирует Home Assistant. Используется для обогащения
now-playing метаданными и для сборки staros:// deeplink'ов из zvuk.com-ссылок.
"""

from __future__ import annotations

import asyncio
import colorsys
import io
import logging
from collections import OrderedDict
from copy import deepcopy
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import zvuk_catalogue as catalog
from . import zvuk_links

_LOGGER = logging.getLogger(__name__)

PROFILE_URL = "https://zvuk.com/api/tiny/profile"
GRAPHQL_URL = "https://zvuk.com/api/v1/graphql"
SEARCH_URL = "https://zvuk.com/api/tiny/search"

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_TIMEOUT = 10.0
_REQUEST_TIMEOUT = 12.0
_SEARCH_TIMEOUT = 15.0
_SEARCH_FRESH = 60.0
_SEARCH_STALE = 15 * 60.0
_SEARCH_CACHE_MAX = 64
_TRANSIENT_STATUS = {429, 502, 503, 504}

_SEARCH_QUERY = """
query search($query: String, $limit: Int = 8) {
  search(query: $query) {
    tracks(limit: $limit) {
      items { id title duration explicit artists { id title }
        release { id title image { src palette } } }
    }
    playlists(limit: $limit) { items { id title image { src palette } } }
    artists(limit: $limit) { items { id title image { src palette } } }
    releases(limit: $limit) {
      items { id title image { src palette } artists { id title } }
    }
  }
}
"""

# getTracks — ПРОВЕРЕНО вживую.
_GET_TRACKS_QUERY = (
    "query getTracks($ids:[ID!]!){getTracks(ids:$ids){"
    "id title duration explicit hasFlac lyrics "
    "artists{id title} release{id title image{src palette}}}}"
)
# Обогащение обложками результатов поиска — ПРОВЕРЕНО вживую.
_GET_ARTISTS_QUERY = "query getArtists($ids:[ID!]!){getArtists(ids:$ids){id image{src palette}}}"
_GET_RELEASES_QUERY = "query getReleases($ids:[ID!]!){getReleases(ids:$ids){id image{src palette}}}"
# Drill-down: детали артиста (релизы + топ-треки) и релиза (треклист).
# ПРОВЕРЕНО вживую.
_GET_RELEASE_QUERY = (
    "query getRelease($ids:[ID!]!){getReleases(ids:$ids){"
    "id title date type image{src palette} artists{id title} "
    "tracks{id title duration explicit hasFlac artists{title}}}}"
)

# Категории поиска: doc_type Звука → (ключ ответа, pt для deeplink).
# release == альбом. Порядок задаёт секции в панели.
_SEARCH_CATEGORIES: tuple[tuple[str, str, str], ...] = (
    ("artist", "artists", "artist"),
    ("release", "releases", "release"),
    ("track", "tracks", "track"),
    ("playlist", "playlists", "playlist"),
)

# pt (playlist type), которые колонка принимает в staros://music deeplink.
# tid — конкретный трек/подкаст-выпуск, pid — коллекция.
_VALID_PT = frozenset({"track", "podcast", "artist", "release", "playlist"})
_PT_TID = frozenset({"track", "podcast"})

# URL для dominant_cover_color приходит из фронтенда панели — серверный GET
# по нему делать можно только на известные CDN обложек (иначе SSRF в LAN).
# Суффиксы покрывают cdn-image.zvuk.com, *.mzstatic.com (iTunes, см.
# cover_client) и *.dzcdn.net (Deezer).
_ALLOWED_COVER_HOST_SUFFIXES = (".zvuk.com", ".mzstatic.com", ".dzcdn.net")
_MAX_COVER_BYTES = 5 * 1024 * 1024
_COLOR_CACHE_MAX = 256


def _is_allowed_cover_url(url: str) -> bool:
    """https + хост из allowlist CDN обложек. Всё остальное — отказ."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        return False
    return any(host.endswith(suffix) for suffix in _ALLOWED_COVER_HOST_SUFFIXES)


def _dominant_color_from_bytes(data: bytes) -> str | None:
    """Доминирующий «живой» цвет картинки → hex. Выполняется в executor.

    Взвешенное по насыщенности среднее (тянем к цветному, а не к серому),
    затем поднимаем насыщенность и держим светлоту в приятном для glow
    диапазоне. Pillow импортируется лениво — модуль остаётся импортируемым
    без Pillow (нужен только для этого пути).
    """
    from PIL import Image  # ленивый импорт: Pillow нужен только здесь

    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((48, 48))
    px = im.load()
    w, h = im.size
    r = g = b = wsum = 0.0
    for y in range(h):
        for x in range(w):
            rr, gg, bb = px[x, y]
            mx, mn = max(rr, gg, bb), min(rr, gg, bb)
            sat = 0.0 if mx == 0 else (mx - mn) / mx
            weight = 0.15 + sat * sat  # приоритет насыщенным пикселям
            r += rr * weight
            g += gg * weight
            b += bb * weight
            wsum += weight
    if wsum == 0:
        return None
    r, g, b = r / wsum, g / wsum, b / wsum
    hh, ll, ss = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    ss = min(1.0, ss * 1.35 + 0.1)
    ll = min(0.68, max(0.45, ll))
    rr, gg, bb = colorsys.hls_to_rgb(hh, ll, ss)
    return f"#{round(rr * 255):02x}{round(gg * 255):02x}{round(bb * 255):02x}"


class ZvukClient:
    """Клиент публичного API Sber Звук (анонимный токен + GraphQL)."""

    def __init__(self) -> None:
        """Создать клиент. Сетевые ресурсы поднимаются лениво."""
        self._token: str | None = None
        self._client: httpx.AsyncClient | None = None
        self._color_cache: dict[str, str | None] = {}
        self._token_lock = asyncio.Lock()
        # Fixed stripes bound bookkeeping without serializing unrelated queries.
        self._search_locks = tuple(asyncio.Lock() for _ in range(16))
        self._search_cache: OrderedDict[tuple[str, int], tuple[float, dict[str, Any]]] = (
            OrderedDict()
        )

    def _http(self) -> httpx.AsyncClient:
        """Лениво создать общий httpx-клиент с cookie-jar и браузерным UA."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                follow_redirects=True,
                timeout=_TIMEOUT,
                headers={"User-Agent": _BROWSER_UA},
            )
        return self._client

    async def aclose(self) -> None:
        """Закрыть httpx-клиент (освободить соединения)."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_token(self, *, force: bool = False) -> str:
        """Вернуть анонимный токен; сериализовать получение общего cookie/token."""
        if self._token and not force:
            return self._token
        async with self._token_lock:
            if self._token and not force:
                return self._token
            resp = await self._request("GET", PROFILE_URL)
            data = resp.json()
            result = data.get("result") if isinstance(data, dict) else None
            token = result.get("token") if isinstance(result, dict) else None
            if not isinstance(token, str) or not token:
                raise ValueError("Звук: токен не найден в /profile")
            self._token = token
            return token

    @staticmethod
    def _transient(exc: BaseException) -> bool:
        """Only explicitly recoverable failures may use stale search results."""
        return isinstance(exc, (httpx.RequestError, TimeoutError)) or (
            isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in _TRANSIENT_STATUS
        )

    async def _request(
        self, method: str, url: str, *, auth: bool = False, **kwargs: Any
    ) -> httpx.Response:
        """Read-only catalogue request: at most three attempts, bounded wall time."""
        try:
            async with asyncio.timeout(_REQUEST_TIMEOUT):
                token = await self.get_token() if auth else None
                refreshed = False
                for attempt in range(3):
                    try:
                        headers = {"X-Auth-Token": token} if token else {}
                        resp = await self._http().request(method, url, headers=headers, **kwargs)
                        if resp.status_code == 401 and auth and not refreshed:
                            refreshed = True
                            # Another concurrent request may already have refreshed it.
                            if token == self._token:
                                token = await self.get_token(force=True)
                            else:
                                token = self._token
                            if attempt < 2:
                                continue
                        resp.raise_for_status()
                        return resp
                    except httpx.HTTPError as exc:
                        if not self._transient(exc) or attempt == 2:
                            raise
                    await asyncio.sleep(0.1 * 2**attempt)
        except TimeoutError as exc:
            # Preserve the existing public httpx error contract for drill-down.
            raise httpx.ReadTimeout("Звук: превышено время запроса") from exc
        raise RuntimeError("Звук: исчерпаны попытки запроса")

    async def _graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        """Выполнить read-only GraphQL с bounded retry и одним refresh401."""
        resp = await self._request(
            "POST",
            GRAPHQL_URL,
            auth=True,
            json={"query": query, "variables": variables},
        )
        body = resp.json()
        if not isinstance(body, dict):
            raise ValueError("Звук: неверный GraphQL ответ")
        if body.get("errors"):
            _LOGGER.debug("Звук GraphQL errors: %s", body["errors"])
            if not body.get("data"):
                raise ValueError("Звук: ошибка GraphQL")
        data = body.get("data") or {}
        if not isinstance(data, dict):
            raise ValueError("Звук: неверный GraphQL data")
        return data

    async def get_tracks(self, ids: list[str]) -> list[dict[str, Any]]:
        """Вернуть метаданные в порядке запроса, включая повторы в очереди."""
        requested = [str(i) for i in ids if catalog.valid_id(i)]
        if not requested:
            return []
        unique = list(dict.fromkeys(requested))
        found = {}
        try:
            async with asyncio.timeout(_REQUEST_TIMEOUT):
                for start in range(0, len(unique), 50):
                    data = await self._graphql(
                        _GET_TRACKS_QUERY, {"ids": unique[start : start + 50]}
                    )
                    for row in catalog.items(data.get("getTracks")):
                        found[str(row["id"])] = self._normalize_track(row)
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError) as exc:
            if not found:
                if isinstance(exc, TimeoutError):
                    raise httpx.ReadTimeout("Звук: превышено время запроса") from exc
                raise
            _LOGGER.debug("Звук: получена только часть метаданных очереди: %s", exc)
        return [found[i] for i in requested if i in found]

    @staticmethod
    def _normalize_track(t: dict[str, Any]) -> dict[str, Any]:
        """Привести getTracks-элемент к стабильной форме для очереди."""
        release = catalog.obj(t.get("release"))
        return {
            "id": t.get("id"),
            "title": catalog.text(t.get("title")),
            "artists": [
                {"id": a.get("id"), "title": a["title"]}
                for a in catalog.rows(t.get("artists"))
                if catalog.text(catalog.obj(a).get("title"))
            ],
            "album": {"id": release.get("id"), "title": catalog.text(release.get("title"))},
            **catalog.artwork(release),
            "duration": catalog.duration(t.get("duration")),
            "explicit": bool(t.get("explicit")),
            "has_flac": bool(t.get("hasFlac")),
            "has_lyrics": bool(t.get("lyrics")),
        }

    @staticmethod
    def _year(date_str: Any) -> int | None:
        """ISO-дата → год (int) или None."""
        if isinstance(date_str, str) and len(date_str) >= 4 and date_str[:4].isdecimal():
            return int(date_str[:4])
        return None

    async def _catalogue(self, document: str, **variables: Any) -> dict[str, Any]:
        """Недоступный раздел не мешает остальным вкладкам панели."""
        try:
            return await self._graphql(document, variables)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            _LOGGER.debug("Не удалось загрузить каталог Звука: %s", exc)
            return {}

    def _flat_track(self, t: dict[str, Any], album: dict[str, Any] | None = None) -> dict[str, Any]:
        """Трек панели получает оформление от своего релиза."""
        track = self._normalize_track(t)
        release_id = (album or track["album"]).get("id")
        return {
            "id": str(t["id"]),
            "type": "track",
            "title": track["title"],
            "release_id": str(release_id) if catalog.valid_id(release_id) else None,
            "artists": [a["title"] for a in track["artists"]],
            "duration": track["duration"],
            "explicit": track["explicit"],
            "has_flac": track["has_flac"],
            "cover_url": (album or track)["cover_url"],
            "palette": (album or track)["palette"],
            "pt": "track",
        }

    def _release_page(self, artist: dict[str, Any], cursor: str | None) -> dict[str, Any]:
        page = catalog.obj(artist.get("getCursorReleases"))
        info = catalog.obj(page.get("page_info"))
        releases = []
        for row in catalog.items(page.get("releases", artist.get("releases"))):
            year = self._year(row.get("date"))
            kind = catalog.text(row.get("type")) or "album"
            label = "Сингл" if kind == "single" else "Альбом"
            releases.append(
                {
                    **catalog.card(row, "release"),
                    "subtitle": f"{label} · {year}" if year else label,
                    "year": year,
                    "release_type": kind,
                }
            )
        following = catalog.text(info.get("endCursor")).strip()
        if not releases or info.get("hasNextPage") is not True or following == cursor:
            following = ""
        return {"releases": releases, "cursor": following or None}

    async def get_cards(self, kind: str, ids: list[str]) -> list[dict[str, Any]]:
        """Read a page of share targets or library items, retaining user order."""
        if len(ids) > 50 or not all(catalog.valid_id(i) for i in ids):
            raise ValueError("Неверная страница каталога.")
        if kind == "track":
            return [
                {
                    **t,
                    "id": str(t["id"]),
                    "type": "track",
                    "pt": "track",
                    "artists": [a["title"] for a in t["artists"]],
                }
                for t in await self.get_tracks(ids)
            ]
        if kind not in ("artist", "release", "playlist"):
            raise ValueError("Неизвестный тип музыки.")
        field = "get" + kind.title() + "s"
        query = f"query Library($ids:[ID!]!) {{ {field}(ids:$ids) {{ id title image {{ src palette }} }} }}"
        data = await self._graphql(query, {"ids": ids})
        cards = {str(r["id"]): catalog.card(r, kind) for r in catalog.items(data.get(field))}
        return [cards[i] for i in ids if i in cards]

    async def get_discography(self, artist_id: str, cursor: str | None = None) -> dict[str, Any]:
        """Следующая страница релизов. Курсор передаётся без преобразований."""
        if not catalog.valid_id(artist_id):
            return {"releases": [], "cursor": None}
        data = await self._catalogue(catalog.DISCOGRAPHY, ids=[str(artist_id)], cursor=cursor)
        return self._release_page(catalog.by_id(data.get("getArtists"), artist_id), cursor)

    async def get_artist(self, artist_id: str) -> dict[str, Any] | None:
        """Жанры, похожие артисты, топ треков и первая страница дискографии."""
        if not catalog.valid_id(artist_id):
            return None
        data = await self._catalogue(catalog.ARTIST, ids=[str(artist_id)], cursor=None)
        artist = catalog.by_id(data.get("getArtists"), artist_id)
        if not artist:
            return None
        genres = [
            catalog.text(g.get("rname")) or catalog.text(g.get("name"))
            for g in catalog.rows(artist.get("genres"))
            if isinstance(g, dict)
        ]
        return {
            **catalog.card(artist, "artist"),
            **self._release_page(artist, None),
            "genres": [name for name in genres if name],
            "related_artists": [
                catalog.card(item, "artist") for item in catalog.items(artist.get("relatedArtists"))
            ],
            "tracks": [self._flat_track(t) for t in catalog.items(artist.get("popularTracks"))],
        }

    async def get_release(self, release_id: str) -> dict[str, Any] | None:
        """Детали релиза для drill-down — шапка и полный треклист."""
        if not catalog.valid_id(release_id):
            return None
        data = await self._catalogue(_GET_RELEASE_QUERY, ids=[str(release_id)])
        release = catalog.by_id(data.get("getReleases"), release_id)
        if not release:
            return None
        album = catalog.card(release, "release")
        artists = [
            {"id": str(a["id"]), "title": catalog.text(a.get("title"))}
            for a in catalog.items(release.get("artists"))
        ]
        return {
            **album,
            "year": self._year(release.get("date")),
            "release_type": catalog.text(release.get("type")) or "album",
            "artists": artists,
            "artist": ", ".join(a["title"] for a in artists if a["title"]),
            "tracks": [self._flat_track(t, album) for t in catalog.items(release.get("tracks"))],
        }

    async def get_playlist(self, playlist_id: str, offset: int = 0) -> dict[str, Any] | None:
        """Страница публичного плейлиста. Смещение учитывает и пропущенные строки."""
        if not catalog.valid_id(playlist_id) or type(offset) is not int or offset < 0:
            return None
        data = await self._catalogue(
            catalog.PLAYLIST, ids=[str(playlist_id)], limit=catalog.PLAYLIST_LIMIT, offset=offset
        )
        playlist = catalog.by_id(data.get("getPlaylists"), playlist_id)
        if playlist.get("isPublic") is not True:
            return None
        raw = catalog.rows(playlist.get("tracks"))
        end = offset + len(raw)
        total = playlist.get("trackCount")
        if type(total) is not int or total < 0:
            total = end
        return {
            **catalog.card(playlist, "playlist"),
            "tracks": [self._flat_track(t) for t in catalog.items(raw)],
            "total": total,
            "offset": offset,
            "next_offset": end if raw and end < total else None,
        }

    async def get_discover(self) -> dict[str, Any]:
        """Рекомендации и подборки, которые откроются в гостевом режиме."""
        try:
            async with asyncio.timeout(_REQUEST_TIMEOUT):
                blocks = await self._catalogue(catalog.DISCOVER)
                entries = catalog.obj(blocks.get("dynamicBlockV2")).get("items")
                ids = [str(r["id"]) for r in catalog.items(entries)[:12]]
                data = await self._catalogue(catalog.PUBLIC_PLAYLISTS, ids=ids)
                return {"playlists": catalog.playlist_cards(data, ids)}
        except TimeoutError:
            return {"playlists": []}

    async def get_radio(
        self,
        kind: str,
        seed: str = "",
        cursor: int = 0,
        mood: float = 0.5,
        energy: float = 0.5,
        popular: int | None = None,
    ) -> dict[str, Any]:
        """Порция радио от трека/артиста либо гостевой волны по настроению."""
        if type(cursor) is not int or cursor < 0:
            raise ValueError("Некорректное смещение радио")
        if kind == "wave":
            if not all(type(v) in (float, int) and 0 <= v <= 1 for v in (energy, mood)):
                raise ValueError("Настроение и энергия должны быть от 0 до 1")
            options = {"mood": f"energy:{energy},fun:{mood}"}
            if popular is not None:
                if type(popular) is not int or popular not in (0, 1):
                    raise ValueError("Некорректная популярность")
                options["popular"] = popular
            data = await self._catalogue(catalog.WAVE, options=options)
            raw = catalog.rows(data.get("personalWaveContent"))
        elif kind in ("track", "artist") and catalog.valid_id(seed):
            data = await self._catalogue(
                catalog.RADIO, id=str(seed), type=kind.upper(), cursor=cursor
            )
            raw = catalog.rows(catalog.obj(data.get("recommenderRadio")).get("tracks"))
        else:
            raise ValueError("Неизвестный источник радио")
        # recommenderRadio.cursor — размер порции, не абсолютная позиция.
        return {
            "tracks": [self._flat_track(t) for t in catalog.items(raw)],
            "cursor": cursor + len(raw),
        }

    async def quick_search(self, query: str, limit: int = 8) -> dict[str, Any]:
        """Подсказки без дополнительных запросов за обложками."""
        if not query.strip():
            return self._empty_search()
        limit = min(20, max(1, limit))
        try:
            async with asyncio.timeout(3):
                data = await self._catalogue(catalog.QUICK_SEARCH, query=query.strip(), limit=limit)
        except TimeoutError:
            return self._empty_search()
        categories = {kind: key for kind, key, _ in _SEARCH_CATEGORIES}
        raw = {key: {"items": []} for key in categories.values()}
        for item in catalog.items(catalog.obj(data.get("quickSearch")).get("content")):
            kind = catalog.text(item.get("__typename")).lower()
            if kind in categories:
                raw.setdefault("best_item", {"doc_type": kind, "id": item["id"]})
                raw[categories[kind]]["items"].append(item)
        return self._normalize_search(raw, limit, graphql=True)

    async def dominant_cover_color(self, url: str) -> str | None:
        """Доминирующий цвет обложки (hex) для ambient-glow панели.

        Считается на сервере (Pillow), т.к. CDN Звука не отдаёт CORS-заголовки
        и клиентский canvas-разбор невозможен. Кешируется по URL. Тяжёлый
        Pillow-разбор уходит в executor, чтобы не блокировать event loop.
        None — если картинку не удалось получить/разобрать.

        URL приходит из фронтенда: скачиваются только https-обложки с
        известных CDN (allowlist), тело ограничено, сетевые сбои не кэшируются.
        """
        if not url or not _is_allowed_cover_url(url):
            return None
        if url in self._color_cache:
            return self._color_cache[url]
        try:
            data = await self._fetch_cover_limited(url)
        except httpx.HTTPError as exc:
            # Сетевая ошибка ≠ not_found: не кэшируем, retry при следующем вызове.
            _LOGGER.debug("Звук: не удалось скачать обложку %s: %s", url, exc)
            return None
        color: str | None = None
        if data is not None:
            try:
                color = await asyncio.get_running_loop().run_in_executor(
                    None, _dominant_color_from_bytes, data
                )
            except (OSError, ValueError) as exc:
                _LOGGER.debug("Звук: не удалось разобрать обложку %s: %s", url, exc)
        if len(self._color_cache) >= _COLOR_CACHE_MAX:
            self._color_cache.pop(next(iter(self._color_cache)))
        self._color_cache[url] = color
        return color

    async def _fetch_cover_limited(self, url: str) -> bytes | None:
        """Скачать обложку потоково с лимитом размера.

        None — редирект увёл за allowlist или тело больше `_MAX_COVER_BYTES`.
        """
        async with self._http().stream("GET", url) as resp:
            resp.raise_for_status()
            if not _is_allowed_cover_url(str(resp.url)):
                return None
            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                buf += chunk
                if len(buf) > _MAX_COVER_BYTES:
                    return None
            return bytes(buf)

    async def search(self, query: str, limit: int = 8) -> dict[str, Any]:
        """REST + GraphQL search with copied 60s fresh / 15min transient stale LRU.

        The public shape stays {best, artists, releases, tracks, playlists}.
        One total deadline includes lock wait, token, retries and cover enrichment.
        """
        query = query.strip()
        if not query:
            return self._empty_search()
        limit = max(1, min(int(limit), 100))
        key = (query, limit)
        # No await: a fresh hit need not wait for an unrelated colliding stripe.
        cached = self._search_cache.get(key)
        if cached and monotonic() - cached[0] < _SEARCH_FRESH:
            self._search_cache.move_to_end(key)
            return deepcopy(cached[1])
        out: dict[str, Any] | None = None
        source_tasks: list[asyncio.Task] = []
        try:
            async with asyncio.timeout(_SEARCH_TIMEOUT):
                async with self._search_locks[hash(key) % len(self._search_locks)]:
                    cached = self._search_cache.get(key)
                    if cached and monotonic() - cached[0] < _SEARCH_FRESH:
                        self._search_cache.move_to_end(key)
                        return deepcopy(cached[1])
                    async with asyncio.TaskGroup() as group:
                        rest = group.create_task(self._search_source(query, limit, False))
                        gql = group.create_task(self._search_source(query, limit, True))
                        source_tasks = [rest, gql]
                    sources = [rest.result(), gql.result()]
                    results = [result for result, _ in sources if result is not None]
                    if not results:
                        if all(self._transient(exc) for _, exc in sources):
                            return self._stale_search(key)
                        return self._empty_search()
                    out = self._merge_search(results, limit)
                    await self._enrich_search_covers(out)
                    self._cache_search(key, out)
                    return out
        except TimeoutError:
            # TaskGroup has cancelled and joined unfinished providers. A completed
            # provider remains useful even when its sibling exceeded the deadline.
            completed = [task.result() for task in source_tasks if not task.cancelled()]
            results = [result for result, _ in completed if result is not None]
            if out is None and results:
                out = self._merge_search(results, limit)
            if out is not None:
                # Enrichment and the other provider cannot erase already found music.
                self._cache_search(key, out)
                return out
            if any(not self._transient(exc) for _, exc in completed):
                return self._empty_search()
            return self._stale_search(key)

    def _cache_search(self, key: tuple[str, int], out: dict[str, Any]) -> None:
        """Atomic, non-awaiting LRU update; store a private copy of a success."""
        self._search_cache[key] = (monotonic(), deepcopy(out))
        self._search_cache.move_to_end(key)
        while len(self._search_cache) > _SEARCH_CACHE_MAX:
            self._search_cache.popitem(last=False)

    def _stale_search(self, key: tuple[str, int]) -> dict[str, Any]:
        """Return a copy only while the last success is within the stale window."""
        cached = self._search_cache.get(key)
        if cached and monotonic() - cached[0] < _SEARCH_STALE:
            self._search_cache.move_to_end(key)
            return deepcopy(cached[1])
        return self._empty_search()

    async def _search_source(
        self, query: str, limit: int, graphql: bool
    ) -> tuple[dict[str, Any] | None, BaseException | None]:
        """Keep expected provider failures distinct from valid empty results."""
        try:
            if graphql:
                data = await self._graphql(_SEARCH_QUERY, {"query": query, "limit": limit})
                raw = data.get("search")
            else:
                resp = await self._request(
                    "GET",
                    SEARCH_URL,
                    auth=True,
                    params={
                        "query": query,
                        "type": ",".join(cat[0] for cat in _SEARCH_CATEGORIES),
                        "limit": limit,
                    },
                )
                body = resp.json()
                if not isinstance(body, dict):
                    raise ValueError("Звук: неверный REST ответ")
                result = body.get("result")
                raw = result.get("search") if isinstance(result, dict) else None
            if not isinstance(raw, dict):
                raise ValueError("Звук: отсутствует search")
            return self._normalize_search(raw, limit, graphql), None
        except (httpx.HTTPError, ValueError, TypeError, TimeoutError) as exc:
            _LOGGER.debug(
                "Звук search %s не удался для %r: %s", "GraphQL" if graphql else "REST", query, exc
            )
            return None, exc

    def _normalize_search(self, raw: dict[str, Any], limit: int, graphql: bool) -> dict[str, Any]:
        """Normalize the two catalogue schemas into existing panel items."""
        out = self._empty_search()
        best = raw.get("best_item")
        kinds = {cat[0] for cat in _SEARCH_CATEGORIES}
        if (
            isinstance(best, dict)
            and catalog.text(best.get("doc_type")) in kinds
            and catalog.valid_id(best.get("id"))
        ):
            out["best"] = {"type": best["doc_type"], "id": str(best["id"])}
        for kind, key, pt in _SEARCH_CATEGORIES:
            section = raw.get(key)
            items = section.get("items") if isinstance(section, dict) else []
            if not isinstance(items, list):
                continue
            seen: set[str] = set()
            for row in items:
                if not isinstance(row, dict):
                    continue
                ident = row.get("id")
                if not catalog.valid_id(ident):
                    continue
                ident = str(ident)
                if ident in seen:
                    continue
                seen.add(ident)
                normalized = dict(row)
                normalized["title"] = row.get("title") if isinstance(row.get("title"), str) else ""
                if graphql:
                    artists = row.get("artists")
                    normalized["aname"] = (
                        ", ".join(
                            artist["title"]
                            for artist in artists
                            if isinstance(artist, dict) and isinstance(artist.get("title"), str)
                        )
                        if isinstance(artists, list)
                        else None
                    )
                elif not isinstance(row.get("aname"), str):
                    normalized["aname"] = None
                item = self._search_item(normalized, kind, pt)
                if graphql:
                    source = row.get("release") if kind == "track" else row
                    artwork = catalog.artwork(catalog.obj(source))
                    item["cover_url"] = artwork["cover_url"]
                    if artwork["palette"]:
                        item["palette"] = artwork["palette"]
                out[key].append(item)
                if len(out[key]) >= limit:
                    break
        return out

    def _merge_search(self, results: list[dict[str, Any]], limit: int) -> dict[str, Any]:
        """Prefer REST metadata, fill missing fields and append unique GQL items."""
        out = self._empty_search()
        for result in results:
            if out["best"] is None:
                out["best"] = result["best"]
            for _, key, _ in _SEARCH_CATEGORIES:
                by_id = {item["id"]: item for item in out[key]}
                for item in result[key]:
                    previous = by_id.get(item["id"])
                    if previous is not None:
                        for field in (
                            "palette",
                            "cover_url",
                            "subtitle",
                            "artist",
                            "duration",
                            "title",
                        ):
                            if not previous.get(field) and item.get(field):
                                previous[field] = item[field]
                    elif len(out[key]) < limit:
                        copied = dict(item)
                        out[key].append(copied)
                        by_id[item["id"]] = copied
        return out

    @staticmethod
    def _empty_search() -> dict[str, Any]:
        """Пустой каркас результата поиска (все категории — списки)."""
        return {"best": None, "artists": [], "releases": [], "tracks": [], "playlists": []}

    @staticmethod
    def _search_item(it: dict[str, Any], doc_type: str, pt: str) -> dict[str, Any]:
        """Элемент /api/tiny/search → плоский item для панели (без обложки)."""
        aname = it.get("aname")
        if doc_type == "artist":
            subtitle = "Исполнитель"
        elif doc_type == "playlist":
            n = it.get("tracks_number")
            subtitle = f"Плейлист · {n} треков" if n else "Плейлист"
        elif doc_type == "release":
            subtitle = f"{aname} · Альбом" if aname else "Альбом"
        else:  # track
            subtitle = aname or ""
        return {
            "id": str(it["id"]),
            "type": doc_type,
            "title": it.get("title") or "",
            "subtitle": subtitle,
            "artist": aname,
            "cover_url": None,
            "pt": pt,
            "explicit": bool(it.get("explicit")),
            "duration": catalog.duration(it.get("duration")),
        }

    async def _enrich_search_covers(self, out: dict[str, Any]) -> None:
        """Добрать обложки для artists/releases/tracks одним заходом (concurrent)."""

        async def enrich(key: str, query: str, gql_key: str) -> None:
            items = [it for it in out.get(key) or [] if not it.get("cover_url")]
            ids = [it["id"] for it in items]
            if not ids:
                return
            try:
                data = await self._graphql(query, {"ids": ids})
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                _LOGGER.debug("Звук обогащение %s не удалось: %s", key, exc)
                return
            covers = {
                str(row["id"]): catalog.artwork(row) for row in catalog.items(data.get(gql_key))
            }
            for it in items:
                it.update(covers.get(it["id"], {}))

        await asyncio.gather(
            enrich("artists", _GET_ARTISTS_QUERY, "getArtists"),
            enrich("releases", _GET_RELEASES_QUERY, "getReleases"),
            self._enrich_track_covers(out.get("tracks") or []),
        )

    async def _enrich_track_covers(self, tracks: list[dict[str, Any]]) -> None:
        """Обложки треков через getTracks (обложка = обложка релиза)."""
        tracks = [it for it in tracks if not it.get("cover_url")]
        ids = [it["id"] for it in tracks]
        if not ids:
            return
        try:
            metas = await self.get_tracks(ids)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            _LOGGER.debug("Звук обогащение tracks не удалось: %s", exc)
            return
        covers = {str(m["id"]): m for m in metas}
        for it in tracks:
            if meta := covers.get(it["id"]):
                it["cover_url"] = meta["cover_url"]
                it["palette"] = meta["palette"]

    async def search_first_deeplink(self, query: str) -> str | None:
        """Поиск по названию → deeplink первого результата (best → track → …).

        Для сервиса play_music с текстовым запросом. None — если пусто.
        """
        result = await self.search(query, limit=1)
        best = result.get("best")
        if isinstance(best, dict) and best.get("id"):
            for doc_type, _key, pt in _SEARCH_CATEGORIES:
                if doc_type == best["type"]:
                    return self.deeplink_for(pt, best["id"])
        for _doc_type, key, pt in _SEARCH_CATEGORIES:
            items = result.get(key) or []
            if items:
                return self.deeplink_for(pt, items[0]["id"])
        return None

    @staticmethod
    def parse_zvuk_url(url_or_id: str, kind: str | None = None) -> zvuk_links.Target | None:
        """Разобрать прямую ссылку или id с явным типом локально."""
        return zvuk_links.parse(url_or_id, kind)

    async def resolve_link(self, url: str) -> zvuk_links.Target | None:
        """Разобрать также короткую ссылку без cookie и токена каталога."""
        return await zvuk_links.resolve(url, _BROWSER_UA)

    @staticmethod
    def build_deeplink(pt: str, id_param: str, value: str) -> str:
        """Собрать staros://music deeplink из (pt, id_param, value)."""
        return f"staros://music?{id_param}={value}&pt={pt}"

    @staticmethod
    def deeplink_for(pt: str | None, content_id: str | None) -> str | None:
        """Валидированная сборка deeplink из пары (pt, id).

        Единственный путь для недоверенных входов (панель, сервисы): pt только
        из whitelist, id только цифры — инъекция query-параметров невозможна.
        None — если вход невалиден.
        """
        pt_norm = (pt or "").lower()
        cid = str(content_id) if content_id is not None else ""
        if pt_norm not in _VALID_PT or not cid.isdigit():
            return None
        id_param = "tid" if pt_norm in _PT_TID else "pid"
        return ZvukClient.build_deeplink(pt_norm, id_param, cid)
