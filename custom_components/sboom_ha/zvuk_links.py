"""Разбор публичных веб-ссылок и ссылок приложения Звук."""

from __future__ import annotations

import asyncio
import re
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

from .zvuk_catalogue import valid_id

Target = tuple[str, str, str]
_WEB = {"zvuk.com", "www.zvuk.com"}
_SHORT = {"share.zvuk.com", "zvk.onelink.me"}
_KINDS = {
    "artist": ("artist", "pid"),
    "album": ("release", "pid"),
    "release": ("release", "pid"),
    "playlist": ("playlist", "pid"),
    "track": ("track", "tid"),
    "abook": ("podcast", "tid"),
    "podcast": ("podcast", "tid"),
}
_PATH = re.compile(r"/([a-z]+)/([0-9]{1,20})/?", re.I)
_SHORT_PATH = re.compile(r"/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)?/?")


def _target(kind: str, value: str) -> Target | None:
    mapping = _KINDS.get(kind.lower())
    if mapping and valid_id(value):
        return *mapping, value
    return None


def _classify(url: str, *, embedded: bool = False) -> Target | str | None:
    """Вернуть готовую цель, проверенный адрес сокращателя либо отказ."""
    # В метках сокращателя встречаются незакодированные пробелы.
    if len(url) > 4096 or " " in url.partition("?")[0] or re.search(r"[\x00-\x1f\x7f\\]", url):
        return None
    if url.partition("/")[0].lower() in _WEB | _SHORT:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        params = parse_qs(parts.query, max_num_fields=48)
    except ValueError:
        return None
    # Сравниваем netloc целиком, исключая userinfo, порты и произвольные поддомены.
    host = parts.netloc.lower()
    path = parts.path
    if parts.scheme in ("zvukapp", "zvuk"):
        if host != "open":
            path = "/" + host + path
    elif parts.scheme != "https" or host not in _WEB | _SHORT:
        return None

    match = _PATH.fullmatch(path)
    if match and (target := _target(*match.groups())):
        return target
    if embedded:
        return None
    for name in ("af_web_dp", "af_ios_url", "af_android_url", "af_dp", "deep_link_value"):
        if name in params and (target := _classify(params[name][0], embedded=True)):
            return target
    action = (params.get("action_name") or params.get("action") or [""])[0].lower()
    if action and "id" in params:
        return _target(action.removeprefix("open-"), params["id"][0])
    if parts.scheme == "https" and host in _SHORT and _SHORT_PATH.fullmatch(path):
        return url
    return None


def parse(value: str, kind: str | None = None) -> Target | None:
    """Локальный разбор без сетевых обращений."""
    text = (value or "").strip()
    if kind and valid_id(text):
        return _target(kind, text)
    result = _classify(text)
    return result if isinstance(result, tuple) else None


async def resolve(url: str, user_agent: str) -> Target | None:
    """Только два сокращателя. Не загружаем страницы каталога или тела редиректов."""
    target = _classify((url or "").strip())
    if not isinstance(target, str):
        return target
    visited: set[str] = set()
    try:
        async with asyncio.timeout(6), httpx.AsyncClient(follow_redirects=False) as client:
            for _ in range(4):
                if target in visited:
                    return None
                visited.add(target)
                # Явный Request исключает cookie, включая полученные на предыдущем шаге.
                request = httpx.Request("GET", target, headers={"User-Agent": user_agent})
                response = await client.send(request, stream=True)
                try:
                    if not response.has_redirect_location:
                        return None
                    target = _classify(urljoin(target, response.headers["location"]))
                finally:
                    await response.aclose()
                if not isinstance(target, str):
                    return target
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValueError):
        return None
    return None
