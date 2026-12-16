"""Разметка караоке. Время в секундах, пробелы принадлежат предыдущему слову."""

from __future__ import annotations

import asyncio
import json
import re
import xml.etree.ElementTree as ET
from typing import Any

import aiohttp

from .lyrics_client import _LRC_WORD_TAG, USER_AGENT, Lyrics, _split_lrc_line

_SEARCH_URL = "https://lrc.red/api/v1"
_TRACK_URL = re.compile(r"https://lrc\.red/s/[A-Za-z0-9_-]{1,64}\.ttml")
_CLOCK = re.compile(r"(?:[0-9]{1,3}:){0,2}[0-9]{1,6}(?:\.[0-9]{1,9})?(?:ms|s)?")
_YRC_LINE = re.compile(r"\[(\d{1,9}),\d{1,9}\]")
_YRC_WORD = re.compile(r"\((\d{1,9}),(\d{1,9}),\d{1,4}\)")
_MAX_SIZE = 256 * 1024
_MAX_LINES = 1000
_MAX_WORDS = 6000

Line = dict[str, Any]


def _seconds(value: str | None) -> float | None:
    if not value or not _CLOCK.fullmatch(value):
        return None
    if value.endswith("ms"):
        return float(value[:-2]) / 1000
    seconds = 0.0
    for part in value.removesuffix("s").split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def _word(start: float, end: float, text: str) -> Line:
    return {"start": start, "end": end, "text": text}


def _line(start: float | None, text: str, words: list[Line] | None = None) -> Line:
    return {"start": start, "text": text.strip(), "words": words or []}


class _TtmlBuilder(ET.TreeBuilder):
    """Ограничиваем глубину и не допускаем повторной обработки вложенных p."""

    _depth = 0
    _inside_line = False

    def start(self, tag: str, attrs: dict[str, str]) -> ET.Element:
        self._depth += 1
        if self._depth > 32:
            raise ValueError("TTML nesting limit")
        if tag.rsplit("}", 1)[-1] == "p":
            if self._inside_line:
                raise ValueError("Nested TTML lines")
            self._inside_line = True
        return super().start(tag, attrs)

    def end(self, tag: str) -> ET.Element:
        self._depth -= 1
        if tag.rsplit("}", 1)[-1] == "p":
            self._inside_line = False
        return super().end(tag)


def _ttml_lines(document: str, duration: int) -> list[Line]:
    # Строго UTF-8 на входе. Никаких DTD, сущностей, XInclude или внешних
    # ресурсов. До построения дерева ограничиваем также число узлов.
    if "<!" in document or "\0" in document or document.count("<") > 16000:
        return []
    root = ET.fromstring(document, parser=ET.XMLParser(target=_TtmlBuilder()))
    body = root.find("{*}body")
    if body is None:
        return []
    length = _seconds(body.get("dur"))
    if length is not None and abs(length - duration) > 5:
        return []
    lines = []
    count = 0
    for row in body.iterfind(".//{*}p"):
        start = _seconds(row.get("begin"))
        if start is None or start >= duration:
            continue
        words = []
        # Вложенные span содержат бэк-вокал. Берём текст листьев один раз.
        for span in row.iterfind(".//{*}span"):
            if len(span) or not span.text:
                continue
            begin, end = _seconds(span.get("begin")), _seconds(span.get("end"))
            if begin is None or end is None or not begin < end <= duration + 5:
                continue
            text = span.text + (span.tail or "")
            words.append(_word(begin, end, re.sub(r"\s+", " ", text)))
        text = re.sub(r"\s+", " ", "".join(row.itertext())).strip()
        if not text:
            continue
        # Не теряем фрагменты без меток в частично размеченной строке.
        if "".join(w["text"] for w in words).strip() != text:
            words = []
        lines.append(_line(start, text, words))
        count += len(words)
        if len(lines) > _MAX_LINES or count > _MAX_WORDS:
            return []
    return sorted(lines, key=lambda row: row["start"])


def _tagged_lines(synced: str, duration: int | None) -> list[Line]:
    """YRC хранит пары начало/длительность в мс, Enhanced LRC — границы слов."""
    if len(synced) > _MAX_SIZE:
        return []
    rows = []
    for line in synced.splitlines():
        if match := _YRC_LINE.match(line):
            rows.append((int(match[1]) / 1000, line[match.end() :], _YRC_WORD))
        else:
            times, body = _split_lrc_line(line)
            # Метки припева могут повторяться. Не дублируем большие блоки
            # и не применяем абсолютные метки слов к другому времени.
            if len(times) > 1:
                body = _LRC_WORD_TAG.sub("", body)
                if len(times) * len(body) > _MAX_SIZE:
                    return []
            rows.extend((stamp, body, _LRC_WORD_TAG) for stamp in times)
        if len(rows) > _MAX_LINES:
            return []
    rows.sort(key=lambda row: row[0])
    lines = []
    count = 0
    for index, (start, body, pattern) in enumerate(rows):
        matches = list(pattern.finditer(body))
        words = []
        if pattern is _LRC_WORD_TAG and matches and matches[0].start():
            # В Enhanced LRC начало строки может быть меткой первого слова.
            end = _seconds(matches[0][0][1:-1])
            if end and end > start:
                words.append(_word(start, end, body[: matches[0].start()]))
        for i, marker in enumerate(matches):
            following = matches[i + 1] if i + 1 < len(matches) else None
            text = body[marker.end() : following.start() if following else None]
            if not text:
                continue
            if pattern is _YRC_WORD:
                begin = int(marker[1]) / 1000
                end = (int(marker[1]) + int(marker[2])) / 1000
            else:
                begin = _seconds(marker[0][1:-1])
                end = (
                    _seconds(following[0][1:-1])
                    if following
                    else (rows[index + 1][0] if index + 1 < len(rows) else duration)
                )
            if begin is None or end is None or begin >= end:
                words = []
                break
            words.append(_word(begin, end, text))
        text = pattern.sub("", body)
        if text.strip():
            if "".join(w["text"] for w in words).strip() != text.strip():
                words = []
            lines.append(_line(start, text, words))
            count += len(words)
            if count > _MAX_WORDS:
                return []
    return lines


def cached_lines(lyrics: Lyrics | None, duration: int | None) -> list[Line]:
    """Предпочитаем готовую разметку. Камера и сенсоры читают старый timeline."""
    if not lyrics or lyrics.instrumental:
        return []
    for raw in (lyrics.yrc, lyrics.synced):
        if raw and ("<" in raw or _YRC_WORD.search(raw)):
            tagged = _tagged_lines(raw, duration)
            if any(row["words"] for row in tagged):
                return tagged
    if lyrics.timeline:
        rows = []
        remaining = _MAX_SIZE
        for t, text in lyrics.timeline[:_MAX_LINES]:
            remaining -= len(text)
            if remaining < 0:
                break
            if text.strip():
                rows.append(_line(t, text))
        return rows
    return [
        _line(None, line) for line in (lyrics.plain or "")[:_MAX_SIZE].splitlines() if line.strip()
    ][:_MAX_LINES]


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
    except (TimeoutError, aiohttp.ClientError, ValueError, RecursionError, ET.ParseError):
        return None
