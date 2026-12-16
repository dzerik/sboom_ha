"""Optional, private Zvuk sessions. Guest clients never receive a personal token."""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections import defaultdict
from time import monotonic
from uuid import uuid4

from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .lyrics_client import Lyrics, _parse_lrc
from .music_library import _validate, library_page
from .word_lyrics import cached_lines
from .zvuk_personal import PersonalAuthError, PersonalZvuk

_KEY = f"{DOMAIN}.zvuk_accounts"


class AccountError(Exception):
    """Fixed error code safe to send to a UI."""


def get_accounts(hass):
    if _KEY not in hass.data:
        hass.data[_KEY] = MusicAccounts(hass, factory=PersonalZvuk)
    return hass.data[_KEY]


async def close_accounts(hass):
    manager = hass.data.pop(_KEY, None)
    if manager:
        await manager.close()


class MusicAccounts:
    """Serialize actions per HA owner and commit changes to a single private store."""

    def __init__(self, hass, *, factory):
        self.hass = hass
        self.store = Store(hass, 1, _KEY, private=True, atomic_writes=True)
        self._factory = factory
        self._write = asyncio.Lock()
        self._locks = defaultdict(asyncio.Lock)
        self._clients = {}
        self._users = None
        self._closed = False

    async def _read(self, owner):
        if not isinstance(owner, str) or not owner or self._closed:
            raise AccountError("unauthorized")
        if self._users is None:
            async with self._write:
                if self._users is None:
                    self._users = await self.store.async_load() or {}
        return self._users.get(owner, {})

    async def _save(self, owner, record):
        async with self._write:
            users = self._users.copy()
            if record:
                users[owner] = record
            else:
                users.pop(owner, None)
            await self.store.async_save(users)
            self._users = users

    async def status(self, owner):
        data = await self._read(owner)
        return {
            "connected": bool(data.get("token")),
            "expired": bool(data.get("expired")),
            "revision": data.get("revision", ""),
        }

    async def _drop(self, owner):
        if cached := self._clients.pop(owner, None):
            await cached[0].aclose()

    async def close(self):
        self._closed = True
        for owner in list(self._locks):
            async with self._locks[owner]:
                await self._drop(owner)

    async def connect(self, owner, token, revision):
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{12,4096}", token):
            raise AccountError("invalid_token")
        async with self._locks[owner]:
            old = await self._read(owner)
            if revision != old.get("revision", ""):
                raise AccountError("account_changed")
            # HTTPX loads the system CA bundle when creating its SSL context.
            client = await asyncio.to_thread(self._factory, token)
            try:
                profile = await client.validate()
                if not profile:
                    raise AccountError("invalid_token")
                data = {"token": token, "profile": profile, "revision": uuid4().hex}
                if profile == old.get("profile") and "library" in old:
                    data["library"] = old["library"]
                await self._save(owner, data)
            except BaseException:
                await client.aclose()
                raise
            await self._drop(owner)
            self._clients[owner] = (client, monotonic())
        return await self.status(owner)

    async def request(self, owner, msg):
        async with self._locks[owner]:
            record = await self._read(owner)
            if not record or msg.get("revision") != record.get("revision"):
                raise AccountError("account_changed")
            if msg["action"] == "disconnect":
                await self._save(owner, None)
                await self._drop(owner)
                return await self.status(owner)
            if not record.get("token"):
                raise AccountError("not_connected")
            try:
                return await self._execute(owner, record, msg)
            except PersonalAuthError:
                # Expiry also invalidates tracks queued by this profile in the background.
                from .radio import detach_personal

                await self._save(owner, {"expired": True, "revision": uuid4().hex})
                await detach_personal(self.hass, owner)
                await self._drop(owner)
                raise AccountError("expired") from None

    async def karaoke(self, owner, fallback, duration):
        """Prefer exact-ID lyrics, preserving word timing. Never share them via the HA cache."""
        tid = fallback.get("track_id")
        if (
            fallback.get("source") in {"disabled", "instrumental", "unsupported"}
            or not isinstance(tid, str)
            or not re.fullmatch("[0-9]{1,20}", tid)
        ):
            return fallback
        try:
            async with asyncio.timeout(4):
                status = await self.status(owner)
                if not status["connected"]:
                    return fallback
                data = await self.request(
                    owner, {"action": "lyrics", "content_id": tid, "revision": status["revision"]}
                )
            text = (data.get("lyrics") or "")[:65536]
            timed = _parse_lrc(text) if data.get("type") == "subtitle" else None
            lines = cached_lines(
                Lyrics(text, text if timed else None, False, "Звук", timed), duration
            )
            if not lines:
                return fallback
            result = dict(fallback)
            old = fallback.get("lines") or []
            if any(row.get("words") for row in old) or (
                old and old[0].get("start") is not None and not timed
            ):
                result["original"] = "\n".join(line["text"] for line in lines)
            else:
                result.update(source="Звук", lines=lines)
            if translation := data.get("translation"):
                result["translation"] = translation[:65536]
            return result
        except Exception:
            return fallback

    async def _client(self, owner, record):
        cached = self._clients.get(owner)
        if cached and monotonic() - cached[1] < 300:
            return cached[0]
        await self._drop(owner)
        client = await asyncio.to_thread(self._factory, record["token"])
        try:
            if await client.validate() != record["profile"]:
                raise PersonalAuthError("profile_changed")
        except BaseException:
            await client.aclose()
            raise
        self._clients[owner] = (client, monotonic())
        return client

    async def _execute(self, owner, record, msg):
        action = msg["action"]
        client = await self._client(owner, record)
        if action in ("sync", "library"):
            data = record.get("library")
            if action == "sync" or data is None:
                data = _validate(await client.collection())
                await self._save(owner, {**record, "library": data})
            if action == "sync":
                return await self.status(owner)
            return await library_page(client, data, {**msg, "action": "library"})
        if action == "flow":
            return await client.flow()
        if action == "recommendations":
            return await client.recommendations()
        if action == "playlists":
            return await client.playlists()
        if action == "lyrics":
            return await client.lyrics(msg["content_id"])
        return await playlist_request(client, msg)


def _edit_revision(page):
    ids = page.get("edit_ids")
    if page.get("owned") is not True or not isinstance(ids, list):
        return None
    return hashlib.sha256(",".join(ids).encode()).hexdigest()


async def playlist_request(client, msg):
    action = msg["action"]
    title = msg.get("title", "").strip()
    ids = msg.get("track_ids")
    pid = msg.get("content_id", "")
    if action in ("create", "rename") and not 1 <= len(title) <= 100:
        raise AccountError("invalid_args")
    if action == "create":
        return await client.create_playlist(title, ids or [])
    if not re.fullmatch(r"[0-9]{1,20}", pid):
        raise AccountError("invalid_args")
    if action == "playlist":
        data = await client.playlist(pid, msg.get("offset", 0))
        return {**data, "edit_revision": _edit_revision(data)}
    if action == "rename":
        await client.rename_playlist(pid, title)
    elif action == "delete":
        await client.delete_playlist(pid)
    elif action == "add" and ids:
        await client.add_tracks(pid, ids)
    elif action == "update" and ids is not None:
        page = await client.playlist(pid)
        current = _edit_revision(page)
        if not current or current != msg.get("edit_revision"):
            raise AccountError("playlist_changed")
        await client.update_playlist(pid, ids, expected_ids=page["edit_ids"])
    else:
        raise AccountError("invalid_args")
    return {"id": pid}
