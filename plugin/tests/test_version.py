"""Tests that the plugin is released together with earthlens."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[2]
_MANIFEST = "plugin/.claude-plugin/plugin.json"


def test_a_release_bumps_the_plugin_version():
    """The plugin carries the package version, and commitizen moves both together."""
    config = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    plugin = json.loads((_ROOT / _MANIFEST).read_text(encoding="utf-8"))
    assert plugin["version"] == config["project"]["version"]
    assert f'{_MANIFEST}:"version"' in config["tool"]["commitizen"]["version_files"]


def test_a_release_updates_the_marketplace():
    """Once PyPI has every package, a guarded job moves the marketplace to the new version."""
    workflow = (_ROOT / ".github/workflows/pypi-release.yml").read_text(
        encoding="utf-8"
    )
    job = yaml.safe_load(workflow)["jobs"]["marketplace"]
    assert set(job["needs"]) == {"resolve", "publish"}
    assert "head_repository.full_name == github.repository" in job["if"]
    # The job holds a token for another repository, so it must not check anything out.
    assert not any("uses" in step for step in job["steps"])
    # A failed `gh` does not stop the step inside a test, so its result is assigned first.
    assert not any('[ "$(gh ' in step["run"] for step in job["steps"])
