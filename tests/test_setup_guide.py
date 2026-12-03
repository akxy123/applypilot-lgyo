"""The setup command works on a machine that is not the author's."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETUP = (ROOT / ".claude" / "commands" / "setup.md").read_text(encoding="utf-8")


def test_setup_states_the_plan_and_the_normal_terminal():
    assert "requires a paid Claude plan (Pro or Max)" in SETUP
    assert "must run in a normal terminal" in SETUP


def test_setup_installs_the_browser_and_covers_both_systems():
    assert "playwright install chromium" in SETUP
    assert ".venv/Scripts/applypilot" in SETUP and ".venv/bin/applypilot" in SETUP
    assert "--no-deps" not in SETUP
