"""Adapters for seconds, cached line lists and karaoke dictionaries."""

from __future__ import annotations

import math
from bisect import bisect_right
from itertools import islice
from typing import Any, Protocol

from .model import Line, Timeline
from .parser import MAX_LINES, MAX_SIZE, estimate_words, parse

Row = dict[str, Any]
Legacy = list[tuple[float, str]]


class CachedLyrics(Protocol):
    plain: str | None
    synced: str | None
    instrumental: bool
    timeline: Legacy | None
    yrc: str | None


def parse_lrc(synced: str) -> Legacy:
    """Keep empty lines for the camera. The sensor may skip them."""
    sheet = parse(synced, format="lrc")
    return [((row.start_ms or 0) / 1000, row.text) for row in sheet.lines]


def current_line(timeline: Legacy | None, position_sec: float) -> str | None:
    if timeline:
        i = bisect_right(timeline, position_sec, key=lambda pair: pair[0]) - 1
        while i >= 0:
            if timeline[i][1]:
                return timeline[i][1]
            i -= 1
    return None


def timeline_at(timeline: Legacy, pos: float) -> tuple[int, str | None, str | None, float | None]:
    """Legacy camera view including empty interludes and an open final line."""
    index = bisect_right(timeline, pos, key=lambda pair: pair[0]) - 1
    current = timeline[index][1] if index >= 0 else None
    following = timeline[index + 1][1] if index + 1 < len(timeline) else None
    progress = None
    if 0 <= index < len(timeline) - 1:
        start, end = timeline[index][0], timeline[index + 1][0]
        progress = (pos - start) / (end - start)
    return index, current, following, progress


def as_rows(sheet: Timeline, *, timing: bool = False) -> list[Row]:
    """Produce detached JSON rows in seconds."""
    result = []
    for line in sheet.lines:
        if not line.text:
            continue
        row: Row = {
            "start": None if line.start_ms is None else line.start_ms / 1000,
            "text": line.text,
            "words": [
                {"start": w.start_ms / 1000, "end": w.end_ms / 1000, "text": w.text}
                for w in line.words
            ],
        }
        if timing:
            row["timing"] = line.timing
        result.append(row)
    return result


def ttml_lines(document: str, duration: int) -> list[Row]:
    return as_rows(parse(document, format="ttml", duration_ms=duration * 1000))


def _from_cache(lyrics: CachedLyrics, duration: int | None) -> Timeline:
    duration_ms = duration * 1000 if duration and duration > 0 else None
    fallback = None
    for raw in (lyrics.yrc, lyrics.synced):
        if not raw:
            continue
        sheet = parse(raw, duration_ms=duration_ms)
        if any(line.words for line in sheet.lines):
            return sheet
        if sheet.format != "plain" and sheet.lines:
            fallback = sheet

    if lyrics.timeline:
        remaining = MAX_SIZE
        rows = []
        for stamp, text in lyrics.timeline[:MAX_LINES]:
            remaining -= len(text)
            if remaining < 0:
                break
            if math.isfinite(stamp) and 0 <= stamp < 10**9:
                rows.append((round(stamp * 1000), text.strip()))
        rows.sort(key=lambda pair: pair[0])
        lines = []
        for i, (start, text) in enumerate(rows):
            end = rows[i + 1][0] if i + 1 < len(rows) else duration_ms
            # Keep the text of old cache entries even when the track duration changed.
            if (
                duration_ms is not None
                and end is not None
                and (start >= duration_ms or end > duration_ms)
            ):
                end = None
            lines.append(Line(start, end, text))
        return Timeline("lrc", tuple(lines))
    if fallback:
        return fallback
    # Disk cache readers historically returned a bounded prefix for plain text.
    text = (lyrics.plain or "")[:MAX_SIZE]
    return Timeline(
        "plain",
        tuple(
            islice(
                (Line(None, None, line.strip()) for line in text.splitlines() if line.strip()),
                MAX_LINES,
            )
        ),
    )


def cached_lines(
    lyrics: CachedLyrics | None,
    duration: int | None,
    *,
    timing: bool = False,
    estimated: bool = False,
) -> list[Row]:
    if not lyrics or lyrics.instrumental:
        return []
    sheet = _from_cache(lyrics, duration)
    if estimated and duration is not None and 0 < duration <= 3600:
        sheet = estimate_words(sheet)
    return as_rows(sheet, timing=timing)
