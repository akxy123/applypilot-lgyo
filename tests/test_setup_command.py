"""Fix 11: the /setup slash command and README getting-started section."""

from pathlib import Path

ROOT = Path(__file__).parent.parent
SETUP = (ROOT / ".claude" / "commands" / "setup.md").read_text(encoding="utf-8")


def test_setup_covers_every_step():
    for needle in ("Python 3.11", "Node.js 18", "Chrome", "claude --version",
                   "python -m venv", "--no-deps python-jobspy", "curl_cffi",
                   "claude auth status", "subscriptionType", "ANTHROPIC_API_KEY",
                   "applypilot doctor", "applypilot init", "normal terminal",
                   "skills_allowlist.json", "red_flags.yaml", "salary floor",
                   "portfolio", "case_studies", "15", "dry run",
                   "applypilot apply --url"):
        assert needle in SETUP, needle


def test_setup_asks_for_no_keys_and_never_submits():
    assert "Ask for NO API keys of any kind" in SETUP
    assert "never pass `--live`" in SETUP
    for line in SETUP.splitlines():
        if line.strip().startswith(("applypilot apply", "4. Run exactly one dry run")):
            assert "--live" not in line.split("Never")[0]


def test_setup_is_tracked_not_ignored():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "!.claude/commands/" in gitignore


def test_readme_getting_started():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "## Getting started with Claude Code" in readme
    assert "`/setup`" in readme
