"""The one-page guide exists, is linked from the README top and carries the safety rules."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_quickstart_is_linked_from_the_top_of_the_readme():
    head = (ROOT / "README.md").read_text(encoding="utf-8").splitlines()[:3]
    assert any("QUICKSTART.md" in line for line in head)


def test_quickstart_covers_the_safety_rules():
    text = (ROOT / "QUICKSTART.md").read_text(encoding="utf-8")
    for needed in ("Pro or Max", "/setup", "review_for_ai.md", "dry run", "--live", "**15**", "--no-hitl", "issues"):
        assert needed in text, needed
