"""Local LRC, extended LRC, YRC and TTML parsing. All intervals use integer milliseconds."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from typing import Literal

from .model import Format, Line, Timeline, Word

MAX_SIZE = 256 * 1024
MAX_LINES = 1000
MAX_WORDS = 6000
_STAMP = re.compile(r"\[(\d{1,2}):(\d{2})\.(\d{2,3})\]")
_TAG = re.compile(r"<(\d{1,2}):(\d{2})\.(\d{2,3})>")
_YRC = re.compile(r"\[(\d{1,9}),(\d{1,9})\]")
_TOKEN = re.compile(r"\((\d{1,9}),(\d{1,9}),\d{1,4}\)")
_CLOCK = re.compile(r"(?:[0-9]{1,3}:){0,2}[0-9]{1,6}(?:\.[0-9]{1,9})?s?")
_WORD = re.compile(r"\S+\s*")


@dataclass(frozen=True, slots=True)
class _Row:
    start: int
    body: str
    end: int | None = None
    element: ET.Element | None = None
    yrc: bool = False


def _stamp(match: re.Match[str]) -> int:
    return (int(match[1]) * 60 + int(match[2])) * 1000 + int(match[3].ljust(3, "0"))


def strip_timestamps(text: str) -> str:
    """Remove bracketed timestamps for provider-specific metadata filtering."""
    return _STAMP.sub("", text)


def _rows(raw: str, yrc: bool) -> list[_Row]:
    rows = []
    remaining = MAX_SIZE
    for line in raw.splitlines():
        # YRC responses can mix millisecond rows with ordinary LRC timestamps.
        if yrc and (marker := _YRC.match(line)):
            start = int(marker[1])
            rows.append(_Row(start, line[marker.end() :], start + int(marker[2]), yrc=True))
        else:
            times = []
            offset = 0
            while match := _STAMP.match(line, offset):
                times.append(_stamp(match))
                offset = match.end()
            body = line[offset:].strip()
            if len(times) > 1:
                body = _TAG.sub("", body)
            remaining -= len(times) * len(body)
            if remaining < 0 or len(times) + len(rows) > MAX_LINES:
                raise ValueError("line limit")
            rows.extend(_Row(t, body) for t in times)
        if len(rows) > MAX_LINES:
            raise ValueError("line limit")
    return rows


def _clock(value: str | None) -> int | None:
    if not value:
        return None
    if re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9})?ms", value):
        return int(value[:-2].split(".")[0])
    if not _CLOCK.fullmatch(value):
        return None
    whole, _, fraction = value.removesuffix("s").partition(".")
    seconds = 0
    for part in whole.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds * 1000 + int(fraction[:3].ljust(3, "0"))


class _Builder(ET.TreeBuilder):
    """Stop nested lines and deep documents while parsing, before processing subtrees."""

    depth = 0
    in_line = False

    def start(self, tag: str, attrs: dict[str, str]) -> ET.Element:
        self.depth += 1
        if self.depth > 32:
            raise ValueError("TTML depth")
        if tag.rsplit("}", 1)[-1] == "p":
            if self.in_line:
                raise ValueError("nested TTML lines")
            self.in_line = True
        return super().start(tag, attrs)

    def end(self, tag: str) -> ET.Element:
        self.depth -= 1
        if tag.rsplit("}", 1)[-1] == "p":
            self.in_line = False
        return super().end(tag)


def _ttml(raw: str, duration: int | None) -> tuple[list[_Row], int | None]:
    if "<!" in raw or "\0" in raw or raw.count("<") > 16000:
        raise ValueError("invalid TTML")
    root = ET.fromstring(raw, parser=ET.XMLParser(target=_Builder()))
    body = root.find("{*}body")
    if body is None:
        raise ValueError("missing TTML body")
    length = _clock(body.get("dur"))
    if duration is not None and length is not None and abs(length - duration) > 5000:
        raise ValueError("duration mismatch")
    if duration is None:
        duration = length
    rows = []
    for node in body.iterfind(".//{*}p"):
        start = _clock(node.get("begin"))
        if start is None or (duration is not None and start >= duration):
            continue
        text = re.sub(r"\s+", " ", "".join(node.itertext())).strip()
        if text:
            end = _clock(node.get("end"))
            span = _clock(node.get("dur"))
            if end is None and span is not None:
                end = start + span
            rows.append(_Row(start, text, end, node))
    return rows, duration


def _spans(node: ET.Element) -> list[Word]:
    words = []
    for span in node.iterfind(".//{*}span"):
        if len(span) or not span.text:
            continue
        begin, end = _clock(span.get("begin")), _clock(span.get("end"))
        if begin is None or end is None:
            return []
        words.append(Word(begin, end, re.sub(r"\s+", " ", span.text + (span.tail or ""))))
    return words


def _tags(row: _Row, end: int | None, yrc: bool) -> tuple[str, list[Word], bool]:
    pattern = _TOKEN if yrc else _TAG
    body = row.body
    matches = list(pattern.finditer(body))
    if not matches:
        return body.strip(), [], False
    if len(matches) > MAX_WORDS + 1:
        raise ValueError("word limit")
    text = pattern.sub("", body).strip()
    words = []
    if not yrc and matches[0].start():
        words.append(Word(row.start, _stamp(matches[0]), body[: matches[0].start()]))
    for i, mark in enumerate(matches):
        following = matches[i + 1] if i + 1 < len(matches) else None
        label = body[mark.end() : following.start() if following else None]
        if not label:
            continue
        if yrc:
            start = int(mark[1])
            stop: int | None = start + int(mark[2])
        else:
            start = _stamp(mark)
            stop = _stamp(following) if following else end
        if stop is None:
            return text, [], True
        words.append(Word(start, stop, label))
    return text, words, True


def _valid(words: list[Word], start: int, end: int | None, text: str) -> bool:
    if not words or "".join(w.text for w in words).strip() != text:
        return False
    previous = start
    for word in words:
        if word.start_ms < previous or word.end_ms <= word.start_ms:
            return False
        previous = word.end_ms
    return end is None or previous <= end


def _build(rows: list[_Row], kind: Format, duration: int | None) -> Timeline:
    if len(rows) > MAX_LINES:
        raise ValueError("line limit")
    if duration is not None:
        rows = [row for row in rows if row.start < duration]
    rows.sort(key=lambda row: row.start)
    issues = []
    lines = []
    remaining = MAX_WORDS
    for index, row in enumerate(rows):
        limit = rows[index + 1].start if index + 1 < len(rows) else duration
        end = row.end
        if end is None or end <= row.start or (limit is not None and limit < end):
            end = limit
        if row.element is None:
            text, words, tagged = _tags(row, end, row.yrc)
        else:
            text = row.body
            words = _spans(row.element)
            tagged = row.element.find(".//{*}span") is not None
        remaining -= len(words)
        if remaining < 0:
            raise ValueError("word limit")
        if tagged and not _valid(words, row.start, end, text):
            issues.append(f"invalid words at line {index + 1}")
            words = []
        lines.append(Line(row.start, end, text, tuple(words)))
    return Timeline(kind, tuple(lines), tuple(issues))


def estimate_words(sheet: Timeline) -> Timeline:
    """Opt-in approximation. Preserve all supplied word intervals and visible gaps."""
    remaining = MAX_WORDS - sum(len(row.words) for row in sheet.lines)
    lines = []
    for row in sheet.lines:
        start, end = row.start_ms, row.end_ms
        if not row.words and start is not None and end is not None and end > start:
            tokens = _WORD.findall(row.text)
            count = len(tokens)
            length = min(end - start, count * 1500)
            if 0 < count <= min(length, remaining):
                edges = [start + round(i * length / count) for i in range(count + 1)]
                words = tuple(Word(edges[i], edges[i + 1], token) for i, token in enumerate(tokens))
                row = replace(row, words=words, estimated=True)
                remaining -= count
        lines.append(row)
    return replace(sheet, lines=tuple(lines))


def parse(
    text: str,
    *,
    format: Format | Literal["auto"] = "auto",
    duration_ms: int | None = None,
    instrumental: bool = False,
    estimated: bool = False,
) -> Timeline:
    """Parse supplied text. Limits and unusable markup are returned as issues."""
    if instrumental or format == "instrumental":
        return Timeline("instrumental")
    if len(text) > MAX_SIZE:
        return Timeline("plain", issues=("size limit",))
    raw = text.removeprefix("\ufeff")
    kind: Format
    if format == "auto":
        if raw.lstrip().startswith(("<tt", "<?xml", "<!")):
            kind = "ttml"
        elif any(_YRC.match(line) for line in raw.splitlines()):
            kind = "yrc"
        elif any(_STAMP.match(line) for line in raw.splitlines()):
            kind = "lrc"
        else:
            kind = "plain"
    else:
        kind = format
    try:
        if kind == "plain":
            lines = tuple(
                Line(None, None, line.strip()) for line in raw.splitlines() if line.strip()
            )
            if len(lines) > MAX_LINES:
                raise ValueError("line limit")
            return Timeline(kind, lines)
        if kind == "ttml":
            rows, duration_ms = _ttml(raw, duration_ms)
        else:
            rows = _rows(raw, kind == "yrc")
        sheet = _build(rows, kind, duration_ms)
    except (ValueError, ET.ParseError) as err:
        return Timeline(kind, issues=(str(err),))
    return estimate_words(sheet) if estimated else sheet
