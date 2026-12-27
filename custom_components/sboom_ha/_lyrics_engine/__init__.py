"""Local lyrics parsing, synchronization and legacy views."""

from .compat import as_rows, cached_lines, current_line, parse_lrc, timeline_at, ttml_lines
from .model import Format, Line, Position, Timeline, Timing, Word
from .parser import MAX_SIZE, estimate_words, parse, strip_timestamps

__all__ = [
    "MAX_SIZE",
    "Format",
    "Line",
    "Position",
    "Timeline",
    "Timing",
    "Word",
    "as_rows",
    "cached_lines",
    "current_line",
    "estimate_words",
    "parse",
    "parse_lrc",
    "strip_timestamps",
    "timeline_at",
    "ttml_lines",
]
