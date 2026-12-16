"""Private per-user snapshots of catalogue IDs. This store contains no credentials."""

from __future__ import annotations

import asyncio
import re
from typing import Any
from uuid import uuid4

from homeassistant.helpers.storage import Store

from .const import DOMAIN

_KEY = f"{DOMAIN}.music"
_SECTIONS = {
    "favorites": ("tracks", "artists", "releases"),
    "playlists": ("playlists",),
    "history": ("history",),
}
_PAGE = 50
_TYPES = {"artists": "artist", "releases": "release", "playlists": "playlist"}


def _validate(data: Any) -> dict[str, list[str]]:
    if not isinstance(data, dict) or set(data) != {"history", "tracks", *_TYPES}:
        raise ValueError("Неверные поля медиатеки.")
    result = {}
    for key, ids in data.items():
        limit = 100 if key == "history" else 2000
        if (
            not isinstance(ids, list)
            or len(ids) > limit
            or any(not isinstance(i, str) or not re.fullmatch("[0-9]{1,20}", i) for i in ids)
        ):
            raise ValueError("Ожидался список идентификаторов музыки.")
        result[key] = list(dict.fromkeys(ids))
    return result


async def _items(client, key, ids):
    if key in ("tracks", "history"):
        return [
            {
                **t,
                "id": str(t["id"]),
                "type": "track",
                "pt": "track",
                "artists": [a["title"] for a in t.get("artists", [])],
                "release_id": str((t.get("album") or {}).get("id") or "") or None,
            }
            for t in await client.get_tracks(ids)
        ]
    return await client.get_cards(_TYPES[key], ids)


class _Library:
    def __init__(self, hass):
        self.lock = asyncio.Lock()
        self.store = Store(hass, 1, _KEY, private=True, atomic_writes=True)
        self.users = None

    async def request(self, owner, msg):
        async with self.lock:
            if self.users is None:
                self.users = await self.store.async_load() or {}
            if msg["action"] != "library":
                users = dict(self.users)
                if msg["action"] == "sync_library":
                    if "revision" in msg and msg["revision"] != users.get(owner, {}).get(
                        "revision"
                    ):
                        raise ValueError("Синхронизация отменена или устарела.")
                    users[owner] = {**_validate(msg.get("collection")), "revision": uuid4().hex}
                else:
                    users.pop(owner, None)
                await self.store.async_save(users)
                self.users = users
            return self.users.get(owner)


async def library_request(hass, client, owner, msg):
    """Only ask for metadata of the requested page. Discard superseded snapshots."""
    if _KEY not in hass.data:
        hass.data[_KEY] = _Library(hass)
    store = hass.data[_KEY]
    data = await store.request(owner, msg)
    result = await library_page(client, data, msg)
    if msg["action"] == "library" and store.users.get(owner) is not data:
        raise ValueError("Медиатека обновилась. Откройте её заново.")
    return result


async def library_page(client, data, msg):
    """Resolve just one page of a snapshot using the matching catalogue session."""
    result = {
        "connected": data is not None,
        "tracks": [],
        "artists": [],
        "playlists": [],
        "releases": [],
        "next_offset": None,
    }
    if data and msg["action"] == "sync_library":
        result["revision"] = data["revision"]
    if not data or msg["action"] != "library":
        return result
    offset = msg.get("offset", 0)
    end = offset + _PAGE
    for key in _SECTIONS[msg.get("section", "favorites")]:
        if len(data[key]) > end:
            result["next_offset"] = end
        if ids := data[key][offset:end]:
            result["tracks" if key == "history" else key] = await _items(client, key, ids)
    return result
