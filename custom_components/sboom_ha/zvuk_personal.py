"""Опциональный HTTP-клиент личного Звука без доступа к HA и гостевому клиенту."""

from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx

from . import zvuk_catalogue as catalog
from . import zvuk_personal_queries as query
from . import zvuk_social as social

# Виртуальные плейлисты «Для вас», как в провайдере Звука для Music Assistant.
_FOR_YOU = ("3", "4", "6", "11", "12", "13", "14", "15")
_MAX_IDS = 2000
_INVALID = "Звук вернул неполные или противоречивые данные."
_AUTH = "Нужен авторизованный личный профиль Звука."
Json = dict[str, Any]


class PersonalError(Exception):
    """Безопасное сообщение без тела ответа, заголовков и URL."""


class PersonalAuthError(PersonalError):
    """Сервис явно отклонил сессию либо вернул гостевой профиль."""


def _id(value: Any) -> str:
    if not catalog.valid_id(value):
        raise PersonalError("Некорректный идентификатор Звука.")
    return str(value)


def _change_id(value: Any, enabled: bool) -> str:
    content_id = _id(value)
    if type(enabled) is not bool or not int(content_id):
        raise PersonalError("Некорректные параметры изменения.")
    return content_id


def _rows(value: Any) -> list:
    if not isinstance(value, list):
        raise PersonalError(_INVALID)
    return value


def _profile_id(result: Any) -> str:
    """Учитывать только согласованные явные признаки из обеих форм профиля."""
    flags = set()
    profiles = [result]
    if "profile" in catalog.obj(result):
        profiles.append(result["profile"])
    for profile in profiles:
        for key in ("is_anonymous", "is_registered"):
            if key in catalog.obj(profile):
                if type(profile[key]) is not bool:
                    raise PersonalError(_INVALID)
                flags.add(not profile[key] if key == "is_anonymous" else profile[key])
    # Гостевой ответ может содержать id или profile со значением null.
    if flags == {False}:
        raise PersonalAuthError(_AUTH)
    if flags != {True} or not all(isinstance(p, dict) for p in profiles):
        raise PersonalError(_INVALID)
    ids = {_id(p["id"]) for p in profiles if "id" in p}
    if len(ids) != 1:
        raise PersonalError(_INVALID)
    user_id = ids.pop()
    if not int(user_id):
        raise PersonalError(_INVALID)
    return user_id


def _title(value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100:
        raise PersonalError("Название должно содержать от 1 до 100 символов.")
    return value.strip()


def _items(ids: list[str]) -> list[Json]:
    if not isinstance(ids, list) or len(ids) > _MAX_IDS:
        raise PersonalError("В плейлисте допускается до 2000 треков.")
    return [{"type": "track", "item_id": _id(i)} for i in ids]


def _snapshot(rows: Any, *, history: bool = False) -> list[str]:
    """Формат tools/sync_zvuk. В истории пропускаем объекты других типов."""
    ids = {}
    for row in _rows(rows):
        if not isinstance(row, dict):
            raise PersonalError(_INVALID)
        if history:
            row = catalog.obj(row.get("mediaContent"))
            if not catalog.valid_id(row.get("id")):
                continue
        ids[_id(row.get("id"))] = None
    return list(ids)[: 100 if history else _MAX_IDS]


def _editable(row: Json, ids: list[str | None]) -> bool:
    """Нельзя заменить весь плейлист по урезанному или повреждённому списку."""
    return (
        type(row.get("trackCount")) is int
        and row["trackCount"] == len(ids) <= _MAX_IDS
        and all(ids)
        and bool(catalog.text(row.get("title")).strip())
        and type(row.get("isPublic")) is bool
    )


def _track_ids(row: Json) -> list[str | None]:
    # Пропуски занимают исходные позиции даже при отсутствии карточек в каталоге.
    return [
        str(t["id"]) if catalog.valid_id(catalog.obj(t).get("id")) else None
        for t in _rows(row.get("tracks"))
    ]


def _public_image(src: Any) -> str | None:
    url = catalog.cover(src)
    if not url:
        return None
    try:
        parts = urlsplit(url)
        if (
            (parts.hostname != "zvuk.com" and not (parts.hostname or "").endswith(".zvuk.com"))
            or parts.username is not None
            or parts.port not in (443, None)
            or parts.fragment
            or any(
                k not in {"type", "id", "size", "format", "v"} for k, _ in parse_qsl(parts.query)
            )
        ):
            return None
    except ValueError:
        return None
    return url


class PersonalZvuk:
    """Один клиент на один личный токен. Нет повторов и смены профиля."""

    def __init__(self, token: str, *, transport: httpx.AsyncBaseTransport | None = None):
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,4096}", token):
            raise PersonalAuthError(_AUTH)
        self._token = token
        self._owner: str | None = None
        self._profile: Json = {}
        self._verified = False
        self._http = httpx.AsyncClient(
            base_url="https://zvuk.com/api/",
            headers={"User-Agent": catalog.USER_AGENT},
            follow_redirects=False,
            transport=transport,
            timeout=10,
            trust_env=False,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def _fields(self, obj: Json) -> Json:
        # Не пропускать отражённый заголовок даже в разрешённых текстовых полях.
        for key, value in obj.items():
            if isinstance(value, str) and self._token in value:
                obj[key] = None
        if "id" in obj and not catalog.valid_id(obj["id"]):
            obj["id"] = None
        if "src" in obj:
            obj["src"] = _public_image(obj["src"])
        return obj

    async def _request(self, path: str, *, payload: Json | None = None, **params: str) -> Json:
        # Исключения транспорта и декодера могут содержать заголовки и тело.
        # Создаём свои уже вне except, чтобы не сохранять исходное исключение.
        status = 0
        body = None
        try:
            async with asyncio.timeout(12):
                response = await self._http.request(
                    "POST" if payload is not None else "GET",
                    path,
                    json=payload,
                    params=params,
                    headers={"X-Auth-Token": self._token},
                )
                status = response.status_code
                if 200 <= status < 300:
                    body = response.json(object_hook=self._fields)
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, OSError, RecursionError):
            pass
        errors = catalog.obj(body).get("errors")
        if status == 401 or any(
            catalog.obj(catalog.obj(err).get("extensions")).get("code")
            in ("UNAUTHENTICATED", "TOKEN_EXPIRED", "INVALID_TOKEN")
            for err in catalog.rows(errors)
        ):
            self._verified = False
            raise PersonalAuthError(_AUTH)
        if status == 0:
            raise PersonalError("Не удалось связаться со Звуком.")
        if not 200 <= status < 300:
            raise PersonalError(f"Запрос к Звуку отклонён (HTTP {status}).")
        if not isinstance(body, dict) or errors or body.get("error"):
            raise PersonalError(_INVALID)
        return body

    async def _open_session(self) -> None:
        """Initialize a dedicated cookie jar before sending credentials to the fixed API."""
        try:
            response = await self._http.get("tiny/profile")
            redirect = response.next_request
            if redirect is not None:
                url = redirect.url
                if (url.scheme, url.host, url.port) != ("https", "zvuk.com", None) or url.userinfo:
                    raise PersonalError(_INVALID)
                response = await self._http.send(redirect)
            if response.is_success:
                return
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, OSError):
            pass
        raise PersonalError("Не удалось открыть сессию Звука.")

    async def validate(self) -> str:
        self._verified = False
        self._profile = {}
        if self._owner is None:
            await self._open_session()
        body = await self._request("tiny/profile")
        user_id = _profile_id(body.get("result"))
        if self._owner is not None and self._owner != user_id:
            raise PersonalError(_INVALID)
        self._profile = social.profile(body["result"], user_id)
        self._owner = user_id
        self._verified = True
        return user_id

    async def profile(self) -> Json:
        if not self._verified:
            await self.validate()
        return self._profile.copy()

    async def social_counts(self) -> dict[str, int | None]:
        if not self._verified or self._owner is None:
            await self.validate()
        owner = _id(self._owner)
        return social.counts(await self._graphql(query.SOCIAL, id=owner), owner)

    async def _graphql(self, operation: str, **variables: Any) -> Json:
        if not self._verified:
            await self.validate()
        body = await self._request(
            "v1/graphql", payload={"query": operation, "variables": variables}
        )
        data = body.get("data")
        if not isinstance(data, dict):
            raise PersonalError(_INVALID)
        return data

    async def collection(self) -> dict[str, list[str]]:
        data = await self._graphql(query.COLLECTION)
        collection = catalog.obj(data.get("collection"))
        result = {
            key: _snapshot(collection.get(key))
            for key in ("tracks", "artists", "releases", "playlists")
        }
        result["history"] = _snapshot(data.get("listeningHistory"), history=True)
        return result

    async def listening_history(self) -> list[str]:
        """История для статистики. В отличие от снимка сохраняет повторные треки."""
        data = await self._graphql(query.HISTORY)
        tracks = [
            catalog.obj(row).get("mediaContent")
            for row in _rows(data.get("listeningHistory"))[:100]
        ]
        return [
            str(track["id"])
            for track in catalog.items(tracks)
            if track.get("__typename", "Track") == "Track"
        ]

    async def hidden(self) -> dict[str, list[str]]:
        data = await self._graphql(query.HIDDEN)
        entries = catalog.obj(data.get("hidden_collection"))
        return {key: _snapshot(entries.get(key)) for key in ("tracks", "artists")}

    async def podcasts(self) -> Json:
        """Подписки на подкасты с ограничением размера, как у снимка коллекции."""
        cards: dict[str, Json] = {}
        cursors: set[str] = set()
        cursor = None
        for _ in range(0, _MAX_IDS, catalog.PLAYLIST_LIMIT):
            data = await self._graphql(query.PODCASTS, count=catalog.PLAYLIST_LIMIT, cursor=cursor)
            collection = catalog.obj(data.get("paginatedCollection"))
            podcasts = catalog.obj(collection.get("podcasts"))
            for row in catalog.items(_rows(podcasts.get("items"))[: catalog.PLAYLIST_LIMIT]):
                cards[str(row["id"])] = social.podcast(row)
            page = catalog.obj(podcasts.get("page"))
            if page.get("hasNextPage") is not True:
                break
            cursor = catalog.text(page.get("endCursor"))
            if not cursor or len(cursor) > 1024 or cursor in cursors:
                raise PersonalError(_INVALID)
            cursors.add(cursor)
        return {"podcasts": list(cards.values())}

    async def listened_episodes(self) -> Json:
        data = await self._graphql(query.LISTENED)
        states = _rows(catalog.obj(data.get("getPlayState")).get("episodes"))
        ids = {}
        for state in states:
            item = state.get("id") if isinstance(state, dict) else state
            if catalog.valid_id(item):
                ids[str(item)] = None
                if len(ids) == _MAX_IDS:
                    break
        ordered = list(ids)
        episodes = []
        for start in range(0, len(ordered), catalog.PLAYLIST_LIMIT):
            page = ordered[start : start + catalog.PLAYLIST_LIMIT]
            details = await self._graphql(query.EPISODES, ids=page)
            rows = catalog.items(_rows(details.get("getEpisodes")))
            found = {str(r["id"]): r for r in rows}
            episodes.extend(social.episode(found[i]) for i in page if i in found)
        return {"episodes": episodes}

    async def lyrics(self, track_id: str) -> Json:
        tid = _id(track_id)
        if not self._verified:
            await self.validate()
        body = await self._request("tiny/lyrics", track_id=tid)
        if "result" not in body or (
            body["result"] is not None and not isinstance(body["result"], dict)
        ):
            raise PersonalError(_INVALID)
        row = catalog.obj(body["result"])
        return {
            "lyrics": catalog.text(row.get("lyrics")),
            "type": catalog.text(row.get("type")) or None,
            "translation": catalog.text(row.get("translation")) or None,
        }

    async def flow(self) -> Json:
        data = await self._graphql(catalog.WAVE, options={"mood": "energy:0.5,fun:0.5"})
        tracks = _rows(data.get("personalWaveContent"))
        try:
            hidden = catalog.obj((await self._graphql(query.HIDDEN)).get("hidden_collection"))
        except PersonalAuthError:
            raise
        except PersonalError:
            # При недоступном списке остаётся персональная выдача самого Звука.
            hidden = {}
        skip_tracks = {str(r["id"]) for r in catalog.items(hidden.get("tracks"))}
        skip_artists = {str(r["id"]) for r in catalog.items(hidden.get("artists"))}
        return {
            "tracks": [
                catalog.flat_track(t)
                for t in catalog.items(tracks)
                if str(t["id"]) not in skip_tracks
                and not any(str(a["id"]) in skip_artists for a in catalog.items(t.get("artists")))
            ],
            "cursor": len(tracks),
        }

    async def _tracks(self, ids: list[str]) -> dict[str, Json]:
        if not ids:
            return {}
        data = await self._graphql(query.TRACKS, ids=list(dict.fromkeys(ids)))
        return {str(t["id"]): t for t in catalog.items(_rows(data.get("getTracks")))}

    async def get_tracks(self, ids: list[str]) -> list[Json]:
        if len(_rows(ids)) > catalog.PLAYLIST_LIMIT:
            raise PersonalError("Слишком много треков на странице.")
        ordered = [_id(i) for i in ids]
        found = await self._tracks(ordered)
        return [catalog.normalize_track(found[i]) for i in ordered if i in found]

    async def get_cards(self, kind: str, ids: list[str]) -> list[Json]:
        if len(_rows(ids)) > catalog.PLAYLIST_LIMIT or kind not in (
            "artist",
            "release",
            "playlist",
            "track",
        ):
            raise PersonalError("Некорректная страница каталога.")
        ordered = [_id(i) for i in ids]
        if not ordered:
            return []
        if kind == "track":
            return [
                {
                    **t,
                    "id": str(t["id"]),
                    "type": "track",
                    "pt": "track",
                    "artists": [a["title"] for a in t["artists"]],
                }
                for t in await self.get_tracks(ordered)
            ]
        if kind == "playlist":
            return await self._playlist_cards(ordered)
        field = "get" + kind.title() + "s"
        operation = f"query Cards($ids:[ID!]!) {{ {field}(ids:$ids) {{ id title image {{ src palette }} }} }}"
        data = await self._graphql(operation, ids=ordered)
        cards = {str(t["id"]): catalog.card(t, kind) for t in catalog.items(_rows(data.get(field)))}
        return [cards[i] for i in ordered if i in cards]

    def _card(self, row: Json) -> Json:
        user = row.get("userId")
        owned = catalog.valid_id(user) and str(user) == self._owner
        card = {**catalog.card(row, "playlist"), "owned": owned}
        count = row.get("trackCount")
        if type(count) is int and count >= 0:
            card["total"] = count
        return card

    async def _playlist_cards(self, ids: list[str]) -> list[Json]:
        data = await self._graphql(query.PLAYLISTS, ids=ids)
        cards = {
            str(t["id"]): self._card(t)
            for t in catalog.items(_rows(data.get("getPlaylists")))
            if t.get("isDeleted", False) is False
        }
        return [cards[i] for i in ids if i in cards]

    async def playlists(self) -> Json:
        data = await self._graphql(query.PLAYLIST_IDS)
        rows = _rows(catalog.obj(data.get("collection")).get("playlists"))
        ids = list(dict.fromkeys(_id(catalog.obj(t).get("id")) for t in rows))
        cards = []
        for start in range(0, len(ids), catalog.PLAYLIST_LIMIT):
            cards.extend(await self._playlist_cards(ids[start : start + catalog.PLAYLIST_LIMIT]))
        return {"playlists": cards}

    async def recommendations(self) -> Json:
        return {"playlists": await self._playlist_cards(list(_FOR_YOU))}

    async def _playlist(self, playlist_id: str, *, tracks: bool, write: bool = False) -> Json:
        pid = _id(playlist_id)
        data = await self._graphql(query.PLAYLIST if tracks else query.PLAYLISTS, ids=[pid])
        rows = _rows(data.get("getPlaylists"))
        if len(rows) != 1 or _id(catalog.obj(rows[0]).get("id")) != pid:
            raise PersonalError(_INVALID)
        row = rows[0]
        if row.get("isDeleted", False) is not False:
            raise PersonalError("Плейлист удалён.")
        if write and not self._card(row)["owned"]:
            raise PersonalError("Можно менять только свои плейлисты.")
        return row

    async def playlist(self, playlist_id: str, offset: int = 0) -> Json:
        if type(offset) is not int or offset < 0:
            raise PersonalError("Некорректное смещение плейлиста.")
        row = await self._playlist(playlist_id, tracks=True)
        card = self._card(row)
        ids = _track_ids(row)
        page = ids[offset : offset + catalog.PLAYLIST_LIMIT]
        found = await self._tracks([i for i in page if i is not None])
        end = offset + len(page)
        if card["owned"] and _editable(row, ids) and all(i in found for i in page):
            card["edit_ids"] = ids
        return {
            **card,
            "is_public": row.get("isPublic") if type(row.get("isPublic")) is bool else None,
            "tracks": [
                {**catalog.flat_track(found[i]), "position": pos}
                for pos, i in enumerate(page, start=offset + 1)
                if i in found
            ],
            "total": card.get("total", len(ids)),
            "offset": offset,
            "next_offset": end if end < len(ids) else None,
        }

    async def _mutate(
        self, operation: str, field: str, *, group: str = "playlist", **variables: Any
    ) -> Any:
        data = await self._graphql(operation, **variables)
        value = catalog.obj(data.get(group)).get(field)
        if field == "create":
            return _id(value)
        if value is not True:
            if group == "playlist":
                raise PersonalError("Звук не подтвердил изменение плейлиста.")
            raise PersonalError("Звук не подтвердил изменение.")

    async def set_collection(self, kind: str, content_id: str, enabled: bool) -> None:
        if kind not in ("track", "artist", "release", "playlist", "podcast"):
            raise PersonalError("Этот тип не поддерживается в коллекции.")
        item = _change_id(content_id, enabled)
        await self._mutate(
            query.SAVE if enabled else query.UNSAVE,
            "addItem" if enabled else "removeItem",
            group="collection",
            id=item,
            type=kind,
        )

    async def set_hidden(self, kind: str, content_id: str, enabled: bool) -> None:
        if kind not in ("track", "artist"):
            raise PersonalError("Скрывать можно только треки и исполнителей.")
        item = _change_id(content_id, enabled)
        await self._mutate(
            query.HIDE if enabled else query.UNHIDE,
            "addItem" if enabled else "removeItem",
            group="hidden_collection",
            id=item,
            type=kind,
        )

    async def set_playlist_public(self, playlist_id: str, enabled: bool) -> None:
        pid = _change_id(playlist_id, enabled)
        row = await self._playlist(pid, tracks=False, write=True)
        if row.get("isDeleted") is not False or type(row.get("isPublic")) is not bool:
            raise PersonalError(_INVALID)
        if row["isPublic"] != enabled:
            await self._mutate(query.VISIBILITY, "setPublic", id=pid, isPublic=enabled)

    async def create_playlist(self, title: str, track_ids: list[str]) -> Json:
        pid = await self._mutate(
            query.CREATE, "create", name=_title(title), items=_items(track_ids)
        )
        return {"id": pid}

    async def rename_playlist(self, playlist_id: str, title: str) -> None:
        name = _title(title)
        row = await self._playlist(playlist_id, tracks=False, write=True)
        await self._mutate(query.RENAME, "rename", id=str(row["id"]), name=name)

    async def add_tracks(self, playlist_id: str, track_ids: list[str]) -> None:
        items = _items(track_ids)
        if not items:
            raise PersonalError("Не выбраны треки.")
        row = await self._playlist(playlist_id, tracks=False, write=True)
        await self._mutate(query.ADD, "addItems", id=str(row["id"]), items=items)

    async def update_playlist(
        self, playlist_id: str, track_ids: list[str], *, expected_ids: list[str] | None = None
    ) -> None:
        items = _items(track_ids)
        row = await self._playlist(playlist_id, tracks=True, write=True)
        current = _track_ids(row)
        if not _editable(row, current):
            raise PersonalError(_INVALID)
        if expected_ids is not None and current != expected_ids:
            raise PersonalError("Состав плейлиста изменился. Откройте его заново.")
        await self._mutate(
            query.UPDATE,
            "update",
            id=str(row["id"]),
            items=items,
            name=row["title"],
            isPublic=row["isPublic"],
        )

    async def delete_playlist(self, playlist_id: str) -> None:
        row = await self._playlist(playlist_id, tracks=False, write=True)
        await self._mutate(query.DELETE, "delete", id=str(row["id"]))
