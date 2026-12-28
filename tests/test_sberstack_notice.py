"""Exercise the shared panel notice without an installed Home Assistant core."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from custom_components.sboom_ha import sberstack_notice as notice


async def test_multiple_speakers_share_one_notice(monkeypatch):
    """Two speakers must not generate two notices or require the panel."""
    speakers = [object(), object()]
    panels = []
    entries = {"sboom_ha": speakers, "sberstack_ui": panels}
    hass = SimpleNamespace(
        data={},
        config=SimpleNamespace(language="ru"),
        config_entries=SimpleNamespace(async_entries=lambda d, **kw: entries.get(d, [])),
    )
    folder = Path(notice.__file__).parent
    strings = json.loads((folder / "translations/ru.json").read_text(encoding="utf-8"))
    labels = {f"component.sboom_ha.common.{k}": v for k, v in strings["common"].items()}
    started, connect = Mock(), Mock()
    create, dismiss = Mock(), Mock()
    monkeypatch.setattr(notice, "async_at_started", started)
    monkeypatch.setattr(notice, "async_dispatcher_connect", connect)
    monkeypatch.setattr(notice, "async_get_translations", AsyncMock(return_value=labels))
    monkeypatch.setattr(notice, "async_get_custom_components", AsyncMock(return_value={}))
    monkeypatch.setattr(notice.persistent_notification, "async_create", create)
    monkeypatch.setattr(notice.persistent_notification, "async_dismiss", dismiss)

    notice.async_watch_sberstack_ui(hass, "sboom_ha")
    notice.async_watch_sberstack_ui(hass, "zvuk")
    started.assert_called_once()
    create.assert_not_called()
    await started.call_args.args[1](hass)
    changed = connect.call_args.args[2]
    changed(None, SimpleNamespace(domain="sboom_ha"))
    create.assert_called_once()
    assert "github.com/dzerik/ha-sberstack-ui" in create.call_args.args[1]
    assert create.call_args.kwargs["notification_id"] == "sberstack_ui_missing"

    panel = SimpleNamespace(
        domain="sberstack_ui", disabled_by=None, state=notice.ConfigEntryState.LOADED
    )
    panels.append(panel)
    changed(None, panel)
    dismiss.assert_called_once_with(hass, "sberstack_ui_missing")

    panel.state = notice.ConfigEntryState.SETUP_ERROR
    changed(None, panel)
    panel.state = notice.ConfigEntryState.SETUP_IN_PROGRESS
    changed(None, panel)
    panel.state = notice.ConfigEntryState.SETUP_ERROR
    changed(None, panel)
    assert create.call_count == 2
