"""Разрешённые поля личного профиля и подкастов Звука."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from . import zvuk_catalogue as catalog

Json = dict[str, Any]

# Не передаём URL личных API, произвольные поддомены, параметры и пути с токенами.
_AVATAR = re.compile(
    r"https://(?:cdn-image\.zvuk\.com/(?:static/)?|zvuk\.com/static/)"
    r"(?:avatars?/)?([A-Za-z0-9_-]{1,128})\.(?:jpg|jpeg|png|webp)"
)


def _registration(value: Any) -> str | None:
    if type(value) is not int or value <= 0:
        return None
    if 10**12 <= value < 10**13:
        value //= 1000
    if value > datetime.now(UTC).timestamp():
        return None
    return datetime.fromtimestamp(value, UTC).date().isoformat()


def profile(result: Json, owner: str) -> Json:
    """Хранить после validate только данные, предназначенные для показа владельцу."""
    row = result.get("profile", result)
    display = catalog.text(row.get("name")).strip()
    # Имя тоже бывает телефоном, почтой или числовым логином.
    valid_name = (
        1 <= len(display) <= 100
        and display[0].isalpha()
        and all(c.isalpha() or c in " -'’." for c in display)
    )
    avatar = _AVATAR.fullmatch(catalog.text(catalog.obj(row.get("image")).get("src")))
    avatar_url = avatar[0] if avatar and owner not in re.findall(r"[0-9]+", avatar[1]) else None
    for source in (result, row):
        token = catalog.text(source.get("token"))
        if token and token in display:
            valid_name = False
        if token and avatar_url and token in avatar_url:
            avatar_url = None
    explicit = row.get("allow_explicit")
    active = row.get("is_active")
    return {
        "name": display if valid_name else None,
        "avatar_url": avatar_url,
        "registered": _registration(row.get("registered")),
        "allow_explicit": explicit if type(explicit) is bool else None,
        "is_active": active if type(active) is bool else None,
    }


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def counts(data: Json, owner: str) -> dict[str, int | None]:
    profiles = catalog.rows(data.get("profiles"))
    row = catalog.obj(profiles[0]) if len(profiles) == 1 else {}
    likes = catalog.obj(row.get("collectionItemData"))
    following = catalog.obj(catalog.obj(data.get("follows")).get("followings"))
    return {
        "followers": _count(likes.get("likesCount")) if str(row.get("id")) == owner else None,
        "following": _count(following.get("count")),
    }


def podcast(row: Json) -> Json:
    names = (
        catalog.text(catalog.obj(a).get("name")).strip() for a in catalog.rows(row.get("authors"))
    )
    return {
        "id": str(row["id"]),
        "title": catalog.text(row.get("title")) or "Подкаст",
        "subtitle": ", ".join(name for name in names if name),
        "cover_url": catalog.obj(row.get("image")).get("src"),
    }


def episode(row: Json) -> Json:
    return {
        "id": str(row["id"]),
        "title": catalog.text(row.get("title")) or "Выпуск",
        "subtitle": catalog.text(catalog.obj(row.get("podcast")).get("title")),
        # getPlayState возвращает только ID, порядковый номер не является временем.
        "position": None,
        "duration": catalog.duration(row.get("duration")),
        "pt": "podcast",
    }
