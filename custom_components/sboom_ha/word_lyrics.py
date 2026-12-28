"""Разметка караоке. Время в секундах, пробелы принадлежат предыдущему слову."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import aiohttp

from ._lyrics_engine import MAX_SIZE as _MAX_SIZE
from ._lyrics_engine import cached_lines as cached_lines
from ._lyrics_engine import ttml_lines as _ttml_lines
from .lyrics_client import USER_AGENT

_SEARCH_URL = "https://lrc.red/api/v1"
_TRACK_URL = re.compile(r"https://lrc\.red/s/[A-Za-z0-9_-]{1,64}\.ttml")

Line = dict[str, Any]


def _normalise(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def _select(
    data: dict,
    title: str,
    artist: str,
    duration: int,
    want_lines: bool,
) -> str | None:
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise ValueError("Invalid lyrics response")
    matches = []
    for item in results[:40]:
        if not isinstance(item, dict):
            continue
        url, seconds = item.get("lyricsUrl"), item.get("duration")
        if not isinstance(url, str) or not _TRACK_URL.fullmatch(url):
            continue
        if type(seconds) not in (int, float) or not abs(seconds - duration) <= 5:
            continue
        name, singer = item.get("track_name"), item.get("artist_name")
        if not isinstance(name, str) or _normalise(name) != _normalise(title):
            continue
        if not isinstance(singer, str) or _normalise(singer) != _normalise(artist):
            continue
        timing = item.get("timing_type")
        if timing == "word" or (want_lines and timing == "line"):
            matches.append((timing != "word", abs(seconds - duration), url))
    return min(matches)[2] if matches else None


async def _read(session: aiohttp.ClientSession, url: str, **kwargs: Any) -> str:
    async with session.get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"},
        allow_redirects=False,
        auto_decompress=False,
        timeout=aiohttp.ClientTimeout(total=4),
        **kwargs,
    ) as response:
        if response.status != 200:
            raise ValueError("Lyrics unavailable")
        payload = bytearray()
        async for chunk in response.content.iter_chunked(16384):
            if len(payload) + len(chunk) > _MAX_SIZE:
                raise ValueError("Lyrics too large")
            payload.extend(chunk)
        return payload.decode("utf-8-sig")


async def fetch_word_lyrics(
    session: aiohttp.ClientSession,
    title: str,
    artist: str,
    duration: int,
    *,
    want_lines: bool = True,
) -> list[Line] | None:
    """Пустой список — нет совпадения. None — временная ошибка, без кэширования."""
    try:
        async with asyncio.timeout(7):
            search = await _read(session, _SEARCH_URL, params={"track": title, "artist": artist})
            url = _select(json.loads(search), title, artist, duration, want_lines)
            if not url:
                return []
            document = await _read(session, url)
            return await asyncio.to_thread(_ttml_lines, document, duration) or None
    except (TimeoutError, aiohttp.ClientError, ValueError, RecursionError):
        return None
