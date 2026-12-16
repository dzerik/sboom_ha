"""Save only explicitly configured originals. Zvuk stream URLs are not export grants."""

from __future__ import annotations

import json
import os
import re
from http.client import HTTPSConnection
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from .music_account import AccountError

MAX_BYTES = 128 * 1024 * 1024
_LIMIT = 1024 * 1024
_SUFFIXES = {".flac", ".mp3", ".ogg", ".wav", ".m4a"}
_BUSY = "sboom_ha.export_in_progress"


def _source(config_path, tid):
    if not re.fullmatch(r"[1-9][0-9]{0,19}", tid):
        return None
    path = Path(config_path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _LIMIT:
        return None
    table = json.loads(path.read_text(encoding="utf-8"))
    value = table.get(tid) if isinstance(table, dict) else None
    if not isinstance(value, str) or len(value) > 2048 or not re.fullmatch(r"[!-~]+", value):
        return None
    parsed = urlsplit(value)
    suffix = Path(parsed.path).suffix.lower()
    if (
        parsed.scheme != "https"
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or not parsed.hostname
        or parsed.port not in (443, None)
        or suffix not in _SUFFIXES
        or "\\" in value
    ):
        return None
    return value, suffix


def _download(url):
    """No personal headers, cookies, proxies, redirects or user-provided request targets."""
    parsed = urlsplit(url)
    conn = HTTPSConnection(parsed.hostname, timeout=12)
    start = monotonic()
    try:
        conn.request("GET", parsed.path)
        response = conn.getresponse()
        if response.status != 200 or (response.length is not None and response.length > MAX_BYTES):
            raise ValueError
        while chunk := response.read(64 * 1024):
            if monotonic() - start > 120:
                raise TimeoutError
            yield chunk
        if response.length:
            raise ValueError
    finally:
        conn.close()


def _is_audio(head, suffix):
    return {
        ".flac": head.startswith(b"fLaC"),
        ".ogg": head.startswith(b"OggS"),
        ".mp3": head.startswith(b"ID3")
        or (len(head) >= 2 and head[0] == 255 and head[1] & 224 == 224),
        ".wav": head.startswith(b"RIFF") and head[8:12] == b"WAVE",
        ".m4a": head[4:8] == b"ftyp",
    }.get(suffix, False)


def _write(directory, filename, url, suffix):
    # Publish a complete file exclusively. A competing write or a symlink can never replace it.
    directory.mkdir(exist_ok=True)
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    temp = f".{uuid4().hex}.part"
    try:
        total = 0
        head = b""
        raw = os.open(temp, os.O_EXCL | os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=fd)
        try:
            with os.fdopen(raw, "wb") as stream:
                for chunk in _download(url):
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise ValueError
                    if len(head) < 16:
                        head += chunk[: 16 - len(head)]
                    stream.write(chunk)
            if not _is_audio(head, suffix):
                raise ValueError
            os.link(temp, filename, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        finally:
            os.unlink(temp, dir_fd=fd)
    finally:
        os.close(fd)


def _check(config, tid, save):
    result = {"available": False, "exists": False}
    try:
        source = _source(config.path("sboom_ha_exports.json"), tid)
        base = config.media_dirs.get("local")
        if not source or not base or not Path(base).is_dir():
            return result
        url, suffix = source
        directory = Path(base) / "SBoom"
        if directory.is_symlink():
            return result
        filename = f"{tid}{suffix}"
        if os.path.lexists(directory / filename):
            return {**result, "exists": True}
        if save:
            _write(directory, filename, url, suffix)
            return {"media_content_id": f"media-source://media_source/local/SBoom/{filename}"}
        return {**result, "available": True}
    except FileExistsError:
        return {**result, "exists": True}
    except Exception:
        if save:
            raise AccountError("export_failed") from None
        return result


async def export_status(hass, tid):
    return await hass.async_add_executor_job(_check, hass.config, tid, False)


async def export_track(hass, tid):
    if hass.data.get(_BUSY):
        raise AccountError("export_failed")
    hass.data[_BUSY] = True
    try:
        result = await hass.async_add_executor_job(_check, hass.config, tid, True)
        if "media_content_id" not in result:
            raise AccountError("export_exists" if result["exists"] else "export_unavailable")
        return result
    finally:
        hass.data.pop(_BUSY, None)
