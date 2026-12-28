"""The offline queue bundled for HACS must match a single wheel."""

import hashlib
import json
from pathlib import Path


def test_playback_queue_bundle():
    root = (
        Path(__file__).resolve().parents[1] / "custom_components" / "sboom_ha" / "_playback_queue"
    )
    receipt = json.loads((root / "WHEEL.json").read_text())
    assert receipt["distribution"] == "playback-queue"
    assert receipt["version"]
    assert set(receipt["files"]) == {
        "__init__.py",
        "core.py",
        "bookmarks.py",
        "py.typed",
        "LICENSE",
        "LICENSE.sboom",
    }
    for name, digest in receipt["files"].items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == digest, name
