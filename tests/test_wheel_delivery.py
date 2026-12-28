"""Check the Salute distributions installed for the HACS integration."""

import json
from importlib import import_module
from importlib.metadata import distribution, version
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "sboom_ha"


def test_mapper_is_shared_by_discovery_and_stereo():
    """Model lookup and both stereo adapters use the installed mapper."""
    from salute_mapper import products, stereo, stereo_identity, stereo_playback
    from sboom_ha import config_flow, stereo_player
    from sboom_ha import stereo as adapter

    assert not list(ROOT.glob("_mapper_*.py"))
    assert config_flow.product_name is products.product_name
    assert adapter.resolve_pair is stereo.resolve_pair
    assert adapter.pair_digest is stereo_identity.pair_digest
    assert adapter.playback is stereo_playback
    assert stereo_player.route_index is stereo_playback.route_index
    assert stereo_player.metadata_index is stereo_playback.metadata_index


def test_minimum_home_assistant_supports_python_313():
    import tomllib

    repo = ROOT.parents[1]
    metadata = json.loads((repo / "hacs.json").read_text())
    tooling = tomllib.loads((repo / "pyproject.toml").read_text())
    assert tuple(map(int, metadata["homeassistant"].split("."))) >= (2025, 2, 0)
    assert tooling["tool"]["ruff"]["target-version"] == "py313"
    assert (repo / ".python-version").read_text().strip() == "3.13"


@pytest.mark.parametrize("package", ["salute-client", "salute-mapper"])
def test_salute_version_matches_manifest_and_requirements(package):
    """Home Assistant and local tests must use the same installed release."""
    manifest = json.loads((ROOT / "manifest.json").read_text())
    requirements = (ROOT.parents[1] / "requirements.txt").read_text().splitlines()
    for entries in (manifest["requirements"], requirements):
        pins = [req for req in entries if req.startswith(package)]
        assert pins == [f"{package}=={version(package)}"]


@pytest.mark.parametrize("module_name", ["salute_client", "salute_mapper"])
def test_salute_module_is_loaded_from_the_installed_package(module_name):
    """Reject a bundled copy or a checkout shadowing the distribution."""
    package = distribution(module_name.replace("_", "-"))
    module = import_module(module_name)
    assert Path(module.__file__).samefile(package.locate_file(f"{module_name}/__init__.py"))
    assert not (ROOT / f"_{module_name}" / "__init__.py").exists()
