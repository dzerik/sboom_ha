"""Receive an optional Zvuk token in an authenticated POST body, never in URLs or WS."""

from __future__ import annotations

import asyncio

from aiohttp import web

from .music_account import AccountError, get_accounts


def register_account_view(hass):
    from homeassistant.components.http import KEY_HASS_USER, HomeAssistantView

    class ConnectView(HomeAssistantView):
        url = "/api/sboom_ha/zvuk/account"
        name = "api:sboom_ha:zvuk:account"
        requires_auth = True

        async def post(self, request):
            return await connect_response(hass, request.get(KEY_HASS_USER), request)

    hass.http.register_view(ConnectView())


async def connect_response(hass, user, request):
    from . import radio

    def error(code, status):
        return web.json_response({"message": code}, status=status)

    owner = getattr(user, "id", None)
    if not isinstance(owner, str) or not owner:
        return error("unauthorized", 401)
    if request.content_type != "application/json" or not 0 < (request.content_length or 0) <= 8192:
        return error("invalid_request", 400)
    try:
        body = await request.json()
    except (ValueError, RecursionError, LookupError):
        return error("invalid_request", 400)
    if not isinstance(body, dict) or set(body) != {"token", "revision"}:
        return error("invalid_request", 400)
    try:
        async with asyncio.timeout(25):
            status = await get_accounts(hass).connect(owner, body["token"], body["revision"])
        await radio.detach_personal(hass, owner)
    except AccountError as exc:
        return error(str(exc), 409 if str(exc) == "account_changed" else 400)
    except Exception as exc:
        from .zvuk_personal import PersonalAuthError

        if isinstance(exc, PersonalAuthError):
            return error("invalid_token", 400)
        return error("zvuk_unavailable", 503)
    return web.json_response(status, headers={"Cache-Control": "no-store"})
