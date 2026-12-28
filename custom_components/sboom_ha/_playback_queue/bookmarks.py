"""The durable view contains identifiers and position only."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .core import State


def snapshot(state: State) -> dict[str, Any]:
    return dict(
        track_ids=list(state.tracks),
        entry_ids=list(state.keys),
        entry_id=state.current,
        index=state.index,
        revision=state.revision,
        position=state.position,
        personal=state.personal,
    )


def restore(record: Mapping[str, Any]) -> State:
    """Validate a legacy snapshot without starting playback or retaining unknown fields."""
    tracks = record.get("track_ids")
    keys = record.get("entry_ids")
    if not isinstance(tracks, list) or not isinstance(keys, list):
        raise ValueError("invalid arrays")
    state = State(
        tuple(tracks),
        tuple(keys),
        record.get("index", -1),
        record.get("revision", ""),
        record.get("position", 0),
        personal=record.get("personal") is True,
        phase="stopped",
    )
    if record.get("entry_id") != state.current:
        raise ValueError("invalid current entry")
    return state
