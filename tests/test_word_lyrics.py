"""Караоке. Только синтетическая разметка и локальные HTTP-ответы."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import aiohttp
import pytest
from sboom_ha.const import OPT_LYRICS_ENABLED, OPT_LYRICS_NETEASE
from sboom_ha.lyrics_client import Lyrics
from sboom_ha.lyrics_manager import LyricsManager

from tests._fakes import build_coordinator, make_entry, make_track

TTML = """<tt xmlns="http://www.w3.org/ns/ttml" xmlns:m="http://www.w3.org/ns/ttml#metadata">
<body dur="4:00"><div>
  <p begin="0.5" end="4.25"><span begin="0.5" end="1.25">Мы</span> <span begin="00:03.100" end="4.25">тут!</span></p>
  <p begin="00:01:02.03" end="64"><span begin="62.03s" end="63s">Да</span>
  <span m:role="x-bg"><span begin="63000ms" end="64.0">(да)</span></span></p>
  <p begin="1:06" end="1:07">Строка</p>
</div></body></tt>"""
RESULT = {
    "artist_name": "Test Artist",
    "track_name": "Test Track",
    "timing_type": "word",
    "duration": 240,
    "lyricsUrl": "https://lrc.red/s/ZZTEST000001.ttml",
}
FALLBACK = Lyrics("Раз", "[00:02.00]Раз", False, "lrclib", [(2.0, "Раз")])


def manager(*, enabled=True, netease=True, lyrics=None, responses=()):
    entry = make_entry()
    entry.options = {OPT_LYRICS_ENABLED: enabled, OPT_LYRICS_NETEASE: netease}
    coord = build_coordinator(entry=entry)
    calls = []
    replies = iter(responses)

    @asynccontextmanager
    async def get(url, **kwargs):
        calls.append((url, kwargs))
        result = next(replies, None)
        assert result is not None, f"Незапланированный запрос к {url}"
        await asyncio.sleep(0)
        if isinstance(result, Exception):
            raise result
        status, data = result
        payload = (json.dumps(data) if isinstance(data, dict) else data).encode()

        async def chunks(size):
            for index in range(0, len(payload), size):
                yield payload[index : index + size]

        yield SimpleNamespace(status=status, content=SimpleNamespace(iter_chunked=chunks))

    instance = LyricsManager(
        coord.hass,
        entry,
        SimpleNamespace(get=get),
        enabled=enabled,
        netease_fallback=netease,
        on_update=lambda: None,
    )
    if lyrics:
        instance.by_track["1001"] = lyrics
    return instance, calls


async def test_word_timing_includes_gaps_nested_vocals_and_untimed_words():
    instance, calls = manager(responses=[(200, {"results": [RESULT]}), (200, TTML)])
    result, other = await asyncio.gather(*(instance.async_karaoke(make_track()) for _ in range(2)))
    assert result == other
    assert result["track_id"] == "1001"
    assert result["source"] == "lrc.red"
    assert result["lines"][0] == {
        "start": 0.5,
        "text": "Мы тут!",
        "words": [
            {"start": 0.5, "end": 1.25, "text": "Мы "},
            {"start": 3.1, "end": 4.25, "text": "тут!"},
        ],
    }
    assert result["lines"][1]["start"] == 62.03
    assert result["lines"][1]["words"][-1] == {"start": 63, "end": 64, "text": "(да)"}
    assert result["lines"][2] == {"start": 66, "text": "Строка", "words": []}
    assert [url for url, _ in calls] == ["https://lrc.red/api/v1", RESULT["lyricsUrl"]]
    for _, options in calls:
        assert options["allow_redirects"] is False
        assert options["auto_decompress"] is False
        assert isinstance(options["timeout"], aiohttp.ClientTimeout)
        assert 0 < options["timeout"].total <= 5
    assert instance.cache_snapshot() == {}


@pytest.mark.parametrize(
    "synced",
    [
        "[00:01.20]<00:01.20>До <00:01.70>ре<00:02.000>\n[00:04.25]Ми",
        "[1200,800](1200,500,0)До (1700,300,0)ре\n[4250,200](4250,200,0)Ми",
    ],
)
async def test_already_synchronised_lrc_or_yrc_needs_no_remote_service(synced):
    instance, _ = manager(lyrics=Lyrics(None, synced, False, "lrclib", None))
    result = await instance.async_karaoke(make_track())
    assert result["lines"][0] == {
        "start": 1.2,
        "text": "До ре",
        "words": [
            {"start": 1.2, "end": 1.7, "text": "До "},
            {"start": 1.7, "end": 2.0, "text": "ре"},
        ],
    }
    assert result["lines"][1]["text"] == "Ми"


@pytest.mark.parametrize(
    "changes",
    [
        {"duration": 390},
        {"duration": None},
        {"artist_name": "Guest"},
        {"track_name": "Test Track (Live)"},
        {"lyricsUrl": "https://lrc.red@127.0.0.1/s/ZZTEST000001.ttml"},
        {"lyricsUrl": "https://lrc.red/s/../private.ttml"},
        {"lyricsUrl": "https://lrc.red.evil/s/ZZTEST000001.ttml"},
        {"lyricsUrl": "https://lrc.red/s/ZZTEST000001.ttml?url=http://localhost"},
    ],
)
async def test_unrelated_or_unsafe_result_does_not_trigger_download(changes):
    instance, calls = manager(
        lyrics=FALLBACK,
        responses=[(200, {"results": [{**RESULT, **changes}]})],
    )
    result = await instance.async_karaoke(make_track())
    assert result["lines"] == [{"start": 2, "text": "Раз", "words": []}]
    assert len(calls) == 1


@pytest.mark.parametrize(
    "response",
    [
        (200, "<tt><p>"),
        (200, '<!DOCTYPE tt [<!ENTITY x "test">]><tt><body><p begin="1">&x;</p></body></tt>'),
        (200, '<tt><body><p begin="1">Один</p></body></tt>' + " " * 600_000),
        (200, '<tt><body><p begin="NaN">Два</p></body></tt>'),
        (301, ""),
        TimeoutError(),
    ],
)
async def test_unusable_document_falls_back_to_lines_and_can_retry(response):
    search = (200, {"results": [RESULT]})
    instance, _ = manager(lyrics=FALLBACK, responses=[search, response, search, (200, TTML)])
    assert (await instance.async_karaoke(make_track()))["source"] == "lrclib"
    assert (await instance.async_karaoke(make_track()))["source"] == "lrc.red"
    assert instance.current_for(make_track()) is FALLBACK


async def test_lyrics_disabled_neither_fetches_nor_returns_cached_text():
    instance, calls = manager(enabled=False, lyrics=FALLBACK)
    assert await instance.async_karaoke(make_track()) == {
        "track_id": "1001",
        "source": "disabled",
        "lines": [],
    }
    assert calls == []


async def test_disabled_netease_excludes_old_netease_cache():
    old = Lyrics(None, "[00:01.00]<00:01.00>Раз<00:02.00>", False, "netease", [(1.0, "Раз")])
    instance, _ = manager(lyrics=old, netease=False, responses=[(200, {"results": []})])
    assert (await instance.async_karaoke(make_track()))["lines"] == []


async def test_plain_text_has_no_invented_seek_points():
    plain = Lyrics("Раз\nДва", None, False, "lrclib", None)
    instance, _ = manager(lyrics=plain, responses=[(200, {"results": []})])
    assert (await instance.async_karaoke(make_track()))["lines"] == [
        {"start": None, "text": "Раз", "words": []},
        {"start": None, "text": "Два", "words": []},
    ]


async def test_netease_extra_word_track_is_used_without_altering_camera_text():
    from sboom_ha.lyrics_client import fetch_lyrics

    from tests.test_lyrics_client import _routed_session

    session, _ = _routed_session(
        {
            "lrclib.net": (404, None),
            "music.163.com/api/search/get": (
                200,
                {
                    "result": {
                        "songs": [
                            {"id": 321, "name": "Песня", "artists": [{"name": "Анна"}]},
                        ]
                    }
                },
            ),
            "music.163.com/api/song/lyric": (
                200,
                {
                    "lrc": {"lyric": "[00:02.00]Там"},
                    "yrc": {"lyric": "[2000,400](2000,400,0)Там"},
                },
            ),
        }
    )
    result = await fetch_lyrics(session, "Песня", "Анна")
    assert result.timeline == [(2, "Там")]
    instance, _ = manager(lyrics=result)
    response = await instance.async_karaoke(make_track())
    assert response["lines"][0]["words"] == [{"start": 2, "end": 2.4, "text": "Там"}]
    assert instance.cache_snapshot()["1001"]["synced"] == "[00:02.00]Там"


async def test_nested_or_deep_ttml_document_does_not_duplicate_lines():
    for body in [
        '<p begin="0.5"><p begin="1.0">Раз</p></p>',
        "<div>" * 150 + '<p begin="1.0">Раз</p>' + "</div>" * 150,
    ]:
        instance, _ = manager(
            lyrics=FALLBACK,
            responses=[(200, {"results": [RESULT]}), (200, f"<tt><body>{body}</body></tt>")],
        )
        assert (await instance.async_karaoke(make_track()))["source"] == "lrclib"


async def test_enhanced_lrc_trims_space_and_keeps_repeated_ordinary_lines():
    synced = (
        "[00:01.00] <00:01.00>Раз <00:01.40>два<00:01.80>\n"
        "[00:03.00][00:06.00]Три\n"
        "[00:04.00]Че<00:04.55>ты<00:04.93>ре<00:05.33>"
    )
    instance, _ = manager(lyrics=Lyrics(None, synced, False, "lrclib", None))
    result = await instance.async_karaoke(make_track())
    lines = result["lines"]
    assert [row["start"] for row in lines] == [1, 3, 4, 6]
    assert [row["text"] for row in lines] == ["Раз два", "Три", "Четыре", "Три"]
    assert [word["text"] for word in lines[0]["words"]] == ["Раз ", "два"]
    assert lines[2]["words"][0] == {"text": "Че", "start": 4, "end": 4.55}


async def test_duration_mismatch_inside_ttml_and_search_timeout_are_retryable():
    search = (200, {"results": [RESULT]})
    instance, _ = manager(
        lyrics=FALLBACK,
        responses=[
            TimeoutError(),
            search,
            (200, TTML.replace('dur="4:00"', 'dur="5:00"')),
            search,
            (200, TTML),
        ],
    )
    assert (await instance.async_karaoke(make_track()))["source"] == "lrclib"
    assert (await instance.async_karaoke(make_track()))["source"] == "lrclib"
    assert (await instance.async_karaoke(make_track()))["source"] == "lrc.red"


async def test_most_accurate_version_is_selected_and_invalidated_for_changed_duration():
    best = {**RESULT, "duration": 241, "lyricsUrl": "https://lrc.red/s/ABC123.ttml"}
    search = (200, {"results": [{**RESULT, "duration": 244}, best]})
    instance, calls = manager(responses=[search, (200, TTML), search])
    assert (await instance.async_karaoke(make_track()))["source"] == "lrc.red"
    assert calls[1][0] == best["lyricsUrl"]
    assert (await instance.async_karaoke(make_track(duration_sec=333)))["lines"] == []


def test_timeline_cannot_amplify_a_single_repeated_line():
    from sboom_ha.word_lyrics import cached_lines

    lyrics = SimpleNamespace(
        timeline=[(n, "x" * 2048) for n in range(500)],
        synced=None,
        yrc=None,
        instrumental=False,
        plain=None,
    )
    assert sum(len(row["text"]) for row in cached_lines(lyrics, 501)) <= 256 * 1024
