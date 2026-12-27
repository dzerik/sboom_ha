"""Translate Zvuk book and chapter IDs into native SberBoom playback."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from homeassistant.exceptions import ServiceValidationError
from zvuk_client import ZvukClient, ZvukError
from zvuk_client.spoken_catalogue import spoken_request


def chapter_deeplink(chapter_id: str) -> str:
    """StarOS expects a chapter as tid. A podcast link can ACK without playing."""
    if not re.fullmatch(r"[1-9][0-9]{0,19}", chapter_id):
        raise ServiceValidationError("Укажите числовой ID главы.")
    return f"staros://music?tid={chapter_id}&pt=audiobook"


async def book_deeplink(client: ZvukClient, book_id: str) -> str:
    """Resolve the same first available chapter as the external player."""
    if not re.fullmatch(r"[1-9][0-9]{0,19}", book_id):
        raise ServiceValidationError("Укажите числовой ID книги.")
    try:
        page = await spoken_request(client, {"action": "book", "content_id": book_id})
    except (ZvukError, TimeoutError) as exc:
        raise ServiceValidationError("Не удалось получить главы книги из Zvuk.") from exc
    if not page["items"]:
        raise ServiceValidationError("В этой книге нет доступных глав.")
    return chapter_deeplink(page["items"][0]["id"])


def is_book_url(url: str) -> bool:
    """Call only for validated Zvuk links. SDK 1.0 maps abook and podcast to the same type."""
    return urlsplit(url).path.lower().startswith("/abook/")
