"""An admin can save an explicitly licensed original, never a playback URL."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sboom_ha import websocket_api as ws
from sboom_ha import zvuk_export as export
from sboom_ha.music_account import AccountError


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = tmp_path / "sboom_ha_exports.json"
    cfg.write_text(json.dumps({"42": "https://artist.example/track.flac"}))
    hass = SimpleNamespace(
        data={},
        config=SimpleNamespace(
            path=lambda n: str(tmp_path / n), media_dirs={"local": str(tmp_path)}
        ),
    )

    async def execute(fn, *args):
        return fn(*args)

    hass.async_add_executor_job = execute
    request = Mock(return_value=iter([b"fLaC", b"data"]))
    monkeypatch.setattr(export, "_download", request)
    return hass, tmp_path, cfg, request


async def test_no_export_unless_track_has_explicit_mapping(env):
    hass, root, cfg, request = env
    for url in [
        None,
        "http://host/t.mp3",
        "https://guest:pass@host/song.mp3",
        "https://host/name.m3u8",
        "https://host/song.mp3?token=key",
        "https://host/s.exe",
    ]:
        cfg.write_text(json.dumps({"42": url}))
        assert (await export.export_status(hass, "42"))["available"] is False
        with pytest.raises(AccountError):
            await export.export_track(hass, "42")
    cfg.unlink()
    assert not (await export.export_status(hass, "42"))["available"]
    assert not list(root.iterdir())
    request.assert_not_called()


async def test_save_approved_audio_and_never_overwrite(env):
    hass, root, _cfg, request = env
    ready = await export.export_status(hass, "42")
    assert ready["available"] and "https" not in repr(ready)
    result = await export.export_track(hass, "42")
    assert result["media_content_id"] == "media-source://media_source/local/SBoom/42.flac"
    assert (root / "SBoom" / "42.flac").read_bytes() == b"fLaCdata"
    assert (await export.export_status(hass, "42"))["exists"]
    with pytest.raises(AccountError, match="export_exists"):
        await export.export_track(hass, "42")
    request.assert_called_once_with("https://artist.example/track.flac")


@pytest.mark.parametrize("data", [[b"<html>"], [], [b"fLaC", b"X" * 120]])
async def test_invalid_export_is_cleaned_up(env, monkeypatch, data):
    hass, root, _, request = env
    monkeypatch.setattr(export, "MAX_BYTES", 100)
    request.return_value = iter(data)
    with pytest.raises(AccountError):
        await export.export_track(hass, "42")
    assert not list((root / "SBoom").iterdir())


async def test_no_directory_links(env):
    hass, root, _, request = env
    (root / "SBoom").symlink_to(root)
    with pytest.raises(AccountError):
        await export.export_track(hass, "42")
    request.assert_not_called()


async def test_export_ws_requires_admin_and_bound_session(env, monkeypatch):
    hass, _, _, request = env
    manager = AsyncMock()
    manager.status.return_value = {"connected": True, "revision": "a" * 32}
    monkeypatch.setattr(ws, "get_accounts", lambda hass: manager)
    connection = SimpleNamespace(
        user=SimpleNamespace(id="one", is_admin=False), send_result=Mock(), send_error=Mock()
    )
    message = {"id": 3, "action": "export", "content_id": "42", "revision": "a" * 32}
    await ws.ws_account(hass, connection, message)
    connection.user.is_admin = True
    await ws.ws_account(hass, connection, {**message, "revision": "b" * 32})
    assert connection.send_error.call_count == 2
    request.assert_not_called()
    await ws.ws_account(hass, connection, message)
    connection.send_result.assert_called_once()


async def test_original_wav_survives_fragmented_download(env):
    import io
    import wave

    hass, root, cfg, request = env
    cfg.write_text(json.dumps({"42": "https://artist.example/track.wav"}))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", "NONE"))
        stream.writeframes(bytes(1600))
    data = buffer.getvalue()
    request.return_value = iter((data[:3], data[3:9], data[9:]))
    await export.export_track(hass, "42")
    assert (root / "SBoom/42.wav").read_bytes() == data


@pytest.mark.parametrize(
    ("status", "declared_length", "remaining"),
    [(302, 0, 0), (403, 0, 0), (200, export.MAX_BYTES + 1, 0), (200, 4096, 12)],
)
def test_download_rejects_redirects_errors_and_incomplete_body(
    monkeypatch, status, declared_length, remaining
):
    conn = Mock()
    factory = Mock(return_value=conn)
    monkeypatch.setattr(export, "HTTPSConnection", factory)
    response = conn.getresponse.return_value
    response.status = status
    response.length = declared_length

    def read(_size):
        response.length = remaining
        return b""

    response.read.side_effect = read
    with pytest.raises(ValueError):
        list(export._download("https://artist.example/track.wav"))
    factory.assert_called_once_with("artist.example", timeout=12)
    conn.request.assert_called_once_with("GET", "/track.wav")
    conn.close.assert_called_once_with()


def test_download_streams_without_forwarding_account_headers(monkeypatch):
    conn = Mock()
    monkeypatch.setattr(export, "HTTPSConnection", Mock(return_value=conn))
    response = conn.getresponse.return_value
    response.status = 200
    response.length = None
    response.read.side_effect = [b"fLaC", b"sample", b""]
    assert b"".join(export._download("https://artist.example/tracks/1.flac")) == b"fLaCsample"
    conn.request.assert_called_once_with("GET", "/tracks/1.flac")
    conn.close.assert_called_once_with()
