"""Pure playback decisions. All times are seconds supplied by the caller."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Literal

MAX_TRACKS = 2000
GAP_SECONDS = 3.5
HOLD_SECONDS = 1.5
RESET_SECONDS = 20.0

Phase = Literal["active", "confirming", "waiting", "preparing", "starting", "stopped", "ended"]
Signal = Literal[
    "gap",
    "final",
    "confirm",
    "playing",
    "finished",
    "stop",
    "refill",
    "loaded",
    "ready",
    "started",
    "restore",
]
Action = Literal["check", "cancel", "fetch", "resolve", "play", "seek"]
Items = tuple[tuple[str, str], ...]
_ID = re.compile("[a-zA-Z0-9_-]{1,128}")


class RevisionConflict(ValueError):
    """The submitted revision is stale. No mutation has been applied."""

    def __init__(self, current: str):
        self.current = current
        super().__init__("queue_changed")


def check_revision(current: str, submitted: str | None, *, required: bool = True) -> None:
    if (required or submitted is not None) and current != submitted:
        raise RevisionConflict(current)


def future_order(size: int, current: int, index: int, to: int | None = None) -> tuple[int, ...]:
    """Return a permutation for a move, or the remaining indices after removal."""
    if type(index) is not int or not current < index < size:
        raise ValueError("invalid index")
    order = list(range(size))
    row = order.pop(index)
    if to is not None:
        if type(to) is not int or not current < to < size:
            raise ValueError("invalid destination")
        order.insert(to, row)
    return tuple(order)


def history_offset(size: int, index: int, personal: bool) -> int:
    return max(0, index - 200) if personal and size == MAX_TRACKS else 0


def elapsed_position(position: float, started: float | None, now: float, duration: float) -> int:
    elapsed = now - started if started is not None else 0
    return max(0, min(int(position + elapsed), int(duration) - 1))


def near_end(position: float, duration: float, window: float) -> bool:
    """Accept the full last integer second, including a rounded-down duration."""
    return duration - window < position < duration + 1 and (
        position <= duration + 0.5 or int(position) == int(duration)
    )


def confirm_gap(position: float, duration: float, expected: float, elapsed: float) -> bool:
    """Evidence required before scheduling an empty-pause confirmation."""
    return (
        duration > 2
        and abs(duration - expected) <= 1
        and 0 <= elapsed <= 2.5
        and near_end(position, duration, 2)
        and position + elapsed >= duration - 0.6
    )


def idle_finished(elapsed: float, duration: float) -> bool:
    return elapsed >= duration - min(4, duration * 0.1)


def radio_delay(
    position: float | None,
    duration: float,
    *,
    playing: bool,
    speed: float = 1,
    repeat_one: bool = False,
) -> float | None:
    """Time until the radio adapter must recheck the selected physical output."""
    if repeat_one or position is None:
        return None
    if not playing:
        return 0 if position >= duration else None
    return max(0, duration - position) / max(0.5, speed)


@dataclass(frozen=True, slots=True)
class State:
    """Run and request counters are local to a single queue owner."""

    tracks: tuple[str, ...]
    keys: tuple[str, ...]
    index: int
    revision: str
    position: int = 0
    personal: bool = False
    run: int = 0
    phase: Phase = "active"
    sequence: int = 0
    request: int | None = None
    due: float | None = None
    expires: float | None = None
    pending_final: bool = False

    def __post_init__(self) -> None:
        if (
            type(self.index) is not int
            or not 0 <= self.index < len(self.tracks) <= MAX_TRACKS
            or type(self.position) is not int
            or self.position < 0
            or not isinstance(self.tracks, tuple)
            or not isinstance(self.keys, tuple)
            or len(self.tracks) != len(self.keys)
            or not all(
                isinstance(s, str) and _ID.fullmatch(s)
                for s in (*self.tracks, *self.keys, self.revision)
            )
            or len(set(self.keys)) != len(self.keys)
        ):
            raise ValueError("invalid queue")

    @property
    def current(self) -> str:
        return self.keys[self.index]


@dataclass(frozen=True, slots=True)
class Edit:
    kind: Literal["enqueue", "move", "remove", "configure"]
    revision: str
    new_revision: str
    index: int = -1
    to: int = -1
    items: Items = ()
    keep: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Event:
    kind: Signal
    run: int
    request: int | None = None
    items: Items = ()
    repeat: bool = False
    exact: bool = False
    can_seek: bool = False


@dataclass(frozen=True, slots=True)
class Effect:
    kind: Action
    at: float | None = None
    position: int = 0


@dataclass(frozen=True, slots=True)
class Plan:
    state: State
    actions: tuple[Effect, ...] = ()


def _append(state: State, items: Items) -> State:
    return replace(
        state,
        tracks=state.tracks + tuple(t for t, _ in items),
        keys=state.keys + tuple(k for _, k in items),
    )


def _edit(s: State, event: Edit) -> Plan:
    check_revision(s.revision, event.revision)
    if event.new_revision == s.revision:
        raise ValueError("revision must change")
    result = replace(s, revision=event.new_revision, request=None)
    if event.kind == "enqueue":
        if not event.items or len(event.items) + len(s.tracks) > MAX_TRACKS:
            raise ValueError("invalid size")
        result = _append(result, event.items)
    else:
        if event.kind == "configure":
            order = tuple(i for i, k in enumerate(s.keys) if i <= s.index or k in event.keep)
        elif event.kind in ("move", "remove"):
            if event.kind == "move" and event.to is None:
                raise ValueError("missing destination")
            order = future_order(
                len(s.keys), s.index, event.index, event.to if event.kind == "move" else None
            )
        else:
            raise ValueError("unknown edit")
        result = replace(
            result, tracks=tuple(s.tracks[i] for i in order), keys=tuple(s.keys[i] for i in order)
        )
    cancel = (Effect("cancel"),) if s.request is not None else ()
    if s.phase == "waiting":
        result = replace(result, phase="active")
    return Plan(result, cancel)


def _launch(s: State, index: int, position: int = 0) -> Plan:
    cancelled = (Effect("cancel"),) if s.request is not None or s.due is not None else ()
    state = replace(
        s,
        index=index,
        run=s.run + 1,
        phase="preparing",
        position=position,
        request=None,
        due=None,
        expires=None,
        pending_final=False,
    )
    return Plan(state, (*cancelled, Effect("resolve")))


def _fetch(s: State) -> Plan:
    if s.request is not None or not s.personal:
        return Plan(s)
    return Plan(replace(s, request=s.sequence + 1, sequence=s.sequence + 1), (Effect("fetch"),))


def _finish(s: State, repeat: bool) -> Plan:
    if repeat or s.index + 1 < len(s.tracks):
        return _launch(s, s.index if repeat else s.index + 1)
    if not s.personal:
        return Plan(replace(s, phase="ended", due=None, expires=None, pending_final=False))
    return _fetch(replace(s, phase="waiting", due=None, expires=None, pending_final=False))


def step(s: State, event: Event | Edit, now: float) -> Plan:
    """Consume one observation. The adapter executes effects only for the current owner."""
    if isinstance(event, Edit):
        return _edit(s, event)
    kind = event.kind
    if event.run != s.run:
        return Plan(s)
    if kind == "stop":
        if s.phase == "stopped":
            return Plan(s)
        return Plan(
            replace(
                s,
                phase="stopped",
                run=s.run + 1,
                request=None,
                due=None,
                expires=None,
                pending_final=False,
            ),
            (Effect("cancel"),),
        )
    if kind == "restore" and s.phase == "stopped":
        return _launch(s, s.index, s.position)
    if kind == "ready" and s.phase == "preparing":
        return Plan(replace(s, phase="starting"), (Effect("play"),))
    if kind == "started" and s.phase == "starting":
        seek = event.can_seek and s.position > 0
        return Plan(
            replace(s, phase="active", position=s.position if seek else 0),
            (Effect("seek", position=s.position),) if seek else (),
        )
    if kind == "loaded" and s.request is not None and event.request == s.request:
        state = _append(replace(s, request=None), event.items[: MAX_TRACKS - len(s.tracks)])
        if s.phase == "waiting":
            if state.index + 1 == len(state.tracks):
                return Plan(replace(state, phase="ended"))
            return _launch(state, s.index + 1)
        return Plan(state)
    if s.phase not in ("active", "confirming"):
        return Plan(s)
    if kind == "refill":
        return _fetch(s)
    if kind in ("gap", "final"):
        if s.due is not None and (kind == "gap" or s.pending_final):
            return Plan(s)
        delay = GAP_SECONDS if kind == "gap" else (0.4 if event.exact else HOLD_SECONDS)
        return Plan(
            replace(
                s,
                phase="confirming",
                due=now + delay,
                expires=now + RESET_SECONDS,
                pending_final=kind == "final",
            ),
            (Effect("check", at=now + delay),),
        )
    if kind == "finished":
        return _finish(s, event.repeat)
    if s.due is not None:
        if kind == "playing" or (s.expires is not None and now > s.expires):
            return Plan(
                replace(s, phase="active", due=None, expires=None, pending_final=False),
                (Effect("cancel"),),
            )
        if kind == "confirm" and now >= s.due:
            return _finish(replace(s, due=None, expires=None, pending_final=False), event.repeat)
    return Plan(s)
