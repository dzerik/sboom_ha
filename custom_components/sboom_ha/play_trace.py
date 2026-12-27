"""Optional metadata-only observation of native music commands by Zvuk."""

from __future__ import annotations

import re
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

from .player_tools import player_entity
from .stereo_player import StereoTarget


@contextmanager
def trace_play(hass, owner, target, link, *, operation="sboom/play", catalog=True):
    observe = hass.data.get("zvuk.trace_native")
    if not observe or not isinstance(link, str) or not link.startswith("staros://music?"):
        yield {}
        return
    fields = parse_qs(urlsplit(link).query)
    kind = fields.get("pt", [""])[0]
    if kind not in {"audiobook", "podcast", "track", "playlist", "release", "artist"}:
        yield {}
        return
    player = player_entity(hass, target)
    request = {"kind": kind, "player": player.entity_id if player else ""}
    for key, field in (("tid", "content_id"), ("pid", "playlist_id")):
        value = fields.get(key, [""])[0]
        if re.fullmatch("[0-9]{1,64}", value):
            request[field] = value
    with observe(owner, operation, request) as span:
        yield span
        accepted = span.pop("accepted", False)
        span["response"] = {"accepted": bool(accepted)}
        if not accepted:
            span.update(ok=False, error="command_rejected")
        elif catalog and isinstance(target, StereoTarget) and kind in ("track", "audiobook"):
            span["response"]["confirmed"] = True
