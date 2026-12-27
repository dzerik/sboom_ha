"""Immutable millisecond intervals and stateless position queries."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import Literal

Format = Literal["lrc", "yrc", "ttml", "plain", "instrumental"]
Timing = Literal["plain", "line", "synced", "estimated"]


@dataclass(frozen=True, slots=True)
class Word:
    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True, slots=True)
class Line:
    start_ms: int | None
    end_ms: int | None
    text: str
    words: tuple[Word, ...] = ()
    estimated: bool = False

    @property
    def timing(self) -> Timing:
        if self.words:
            return "estimated" if self.estimated else "synced"
        return "plain" if self.start_ms is None else "line"


@dataclass(frozen=True, slots=True)
class Position:
    line_index: int | None = None
    word_index: int | None = None
    line_progress: float | None = None
    word_progress: float | None = None


@dataclass(frozen=True, slots=True)
class Timeline:
    """Intervals include their start and exclude their end. Equal starts keep file order."""

    format: Format
    lines: tuple[Line, ...] = ()
    issues: tuple[str, ...] = ()

    def at(self, position_ms: int) -> Position:
        """Find the last line to have started and its active word, including after seeks."""
        i = (
            bisect_right(
                self.lines,
                position_ms,
                key=lambda row: row.start_ms if row.start_ms is not None else -1,
            )
            - 1
        )
        if i < 0:
            return Position()
        line = self.lines[i]
        start, end = line.start_ms, line.end_ms
        if start is None or not line.text or (end is not None and position_ms >= end):
            return Position()
        fraction = (position_ms - start) / (end - start) if end is not None else None
        j = bisect_right(line.words, position_ms, key=lambda word: word.start_ms) - 1
        if j < 0 or position_ms >= line.words[j].end_ms:
            return Position(line_index=i, line_progress=fraction)
        word = line.words[j]
        return Position(
            i, j, fraction, (position_ms - word.start_ms) / (word.end_ms - word.start_ms)
        )
