"""The package, `--version` and `doctor` all report the released version."""

import tomllib
from pathlib import Path

from typer.testing import CliRunner

from applypilot import __version__
from applypilot.cli import app

ROOT = Path(__file__).resolve().parent.parent


def test_package_version_matches_the_release():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["version"] == __version__ == "1.0.0b2"


def test_doctor_prints_it(monkeypatch):
    monkeypatch.setattr("applypilot.claude_code.auth_status", lambda: {"loggedIn": False})
    result = CliRunner().invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert f"version {__version__}" in result.output
