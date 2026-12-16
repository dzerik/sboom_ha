"""Optional, private Zvuk sessions. Guest clients never receive a personal token."""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections import defaultdict
from datetime import UTC, datetime
from time import monotonic
from uuid import uuid4

from homeassistant.helpers.storage import Store

from . import zvuk_features as features
from . import zvuk_sharing as sharing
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

    async def _load(self):
        if self._closed:
            raise AccountError("unauthorized")
        if self._users is None:
            async with self._write:
                if self._users is None:
                    self._users = await self.store.async_load() or {}

    async def _read(self, owner):
        if not isinstance(owner, str) or not owner:
            raise AccountError("unauthorized")
        await self._load()
        return self._users.get(owner, {})

    async def binding(self, entry_id):
        """Return a speaker grant without sharing a profile record or token."""
        if not entry_id:
            return None
        await self._load()
        for owner, record in self._users.items():
            if record.get("shared_entry_id") == entry_id and record.get("token"):
                return owner, record["revision"], features.counts(record)
        return None

    async def unbind_entry(self, entry_id):
        binding = await self.binding(entry_id)
        if binding:
            owner = binding[0]
            async with self._locks[owner]:
                record = await self._read(owner)
                if record.get("shared_entry_id") == entry_id:
                    await self._save(owner, {**record, "shared_entry_id": None})

    async def _save(self, owner, record):
        async with self._write:
            users = self._users.copy()
            previous = users.get(owner, {}).get("shared_entry_id")
            grant = (record or {}).get("shared_entry_id")
            if grant and any(
                key != owner and other.get("shared_entry_id") == grant
                for key, other in users.items()
            ):
                raise AccountError("entry_in_use")
            if record:
                users[owner] = record
            else:
                users.pop(owner, None)
            await self.store.async_save(users)
            self._users = users
        for entry_id in {previous, grant} - {None}:
            sharing.notify_shared(self.hass, entry_id)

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
                    data["synced_at"] = old.get("synced_at")
                await self._save(owner, data)
            except BaseException:
                await client.aclose()
                raise
            await self._drop(owner)
            self._clients[owner] = (client, monotonic())
        return await self.status(owner)

    async def request(self, owner, msg, *, shared_entry_id=None, guard=None):
        async with self._locks[owner]:
            record = await self._read(owner)
            if not record or msg.get("revision") != record.get("revision"):
                raise AccountError("account_changed")
            if shared_entry_id is not None:
                if record.get("shared_entry_id") != shared_entry_id or guard is None:
                    raise AccountError("unauthorized")
                await guard()
            if msg["action"] == "share" and msg.get("enabled") is False:
                await self._save(owner, {**record, "shared_entry_id": None})
                return {"shared_entry_id": None}
            if msg["action"] == "disconnect":
                await self._save(owner, None)
                await self._drop(owner)
                return await self.status(owner)
            if not record.get("token"):
                raise AccountError("not_connected")
            try:
                return await self._execute(owner, record, msg, guard=guard)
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

    async def _execute(self, owner, record, msg, *, guard=None):
        action = msg["action"]
        kind = msg.get("kind")
        cid = msg.get("content_id", "")
        enabled = msg.get("enabled")
        if action in {"share", "favorite", "hide", "visibility"} and type(enabled) is not bool:
            raise AccountError("invalid_args")
        if action in {"membership", "favorite", "hide", "visibility"}:
            if not re.fullmatch(r"[1-9][0-9]{0,19}", cid):
                raise AccountError("invalid_args")
            if action != "visibility" and kind not in {*features.COLLECTIONS, "podcast"}:
                raise AccountError("invalid_args")
            if action == "hide" and kind not in {"track", "artist"}:
                raise AccountError("invalid_args")
        if action == "share":
            entry_id = msg.get("entry_id")
            if (
                not entry_id
                or not await sharing.may_share(self.hass, owner)
                or not sharing.speaker(self.hass, entry_id)
            ):
                raise AccountError("unauthorized")
        client = await self._client(owner, record)
        if guard:
            await guard()
        if action in ("sync", "library", "profile", "membership", "share"):
            data = record.get("library")
            if action == "sync" or data is None:
                data = _validate(await client.collection())
                record = {**record, "library": data, "synced_at": datetime.now(UTC).isoformat()}
                await self._save(owner, record)
            if action == "share":
                if not await sharing.may_share(self.hass, owner) or not sharing.speaker(
                    self.hass, entry_id
                ):
                    raise AccountError("unauthorized")
                await self._save(owner, {**record, "shared_entry_id": entry_id})
                return {"shared_entry_id": entry_id}
            if action == "sync":
                return await self.status(owner)
            if action == "profile":
                return await features.profile(client, record)
            if action == "membership":
                return await features.membership(client, record, kind, cid)
            return await library_page(client, data, msg)
        if action == "statistics":
            return await features.statistics(client)
        if action == "hidden":
            return await features.hidden_page(client, msg.get("offset", 0))
        if action == "episodes":
            return await client.listened_episodes()
        if action == "podcasts":
            return await client.podcasts()
        if action == "favorite":
            await client.set_collection(kind, cid, enabled)
            if key := features.COLLECTIONS.get(kind):
                await self._update_snapshot(owner, record, key, cid, enabled)
            return {"enabled": enabled}
        if action == "hide":
            await client.set_hidden(kind, cid, enabled)
            return {"enabled": enabled}
        if action == "visibility":
            await client.set_playlist_public(cid, enabled)
            return {"enabled": enabled}
        if action == "flow":
            return await client.flow()
        if action == "recommendations":
            return await client.recommendations()
        if action == "playlists":
            return await client.playlists()
        if action == "lyrics":
            return await client.lyrics(cid)
        result = await playlist_request(client, msg)
        if action in {"create", "delete"}:
            await self._update_snapshot(
                owner, record, "playlists", str(result["id"]), action == "create"
            )
        return result

    async def _update_snapshot(self, owner, record, key, cid, enabled):
        """Reflect confirmed writes locally without replaying the remote operation."""
        if "library" not in record:
            return
        data = record["library"]
        ids = [item for item in data[key] if item != cid]
        if enabled:
            ids.insert(0, cid)
        await self._save(owner, {**record, "library": {**data, key: ids[:2000]}})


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
