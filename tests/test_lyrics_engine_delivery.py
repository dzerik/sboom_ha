"""Verify the bundled parser offline, without a sibling checkout."""

import hashlib
import json
from pathlib import Path

from sboom_ha import _lyrics_engine as engine
from sboom_ha.lyrics_client import Lyrics
from sboom_ha.word_lyrics import cached_lines


def test_private_engine_matches_wheel():
    directory = Path(engine.__file__).parent
    receipt = json.loads((directory / "WHEEL.json").read_text())
    assert receipt["distribution"] == "lyrics-engine"
    assert receipt["version"]
    assert {
        "compat.py",
        "parser.py",
        "model.py",
        "__init__.py",
        "py.typed",
        "LICENSE",
        "LICENSE.sboom",
    } == set(receipt["files"])
    for filename, digest in receipt["files"].items():
        assert hashlib.sha256((directory / filename).read_bytes()).hexdigest() == digest, filename


def test_cached_words_use_local_engine():
    doc = '<tt><body><p begin="1.001s"><span begin="1.001s" end="1.4s">x</span></p></body></tt>'
    entry = Lyrics("x", doc, False, "local", None)
    assert cached_lines(entry, 3) == [
        {"start": 1.001, "text": "x", "words": [{"start": 1.001, "end": 1.4, "text": "x"}]}
    ]
    assert cached_lines is engine.cached_lines
