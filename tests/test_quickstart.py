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


def test_manual_list_macos_and_what_to_send_a_coach():
    text = (Path(__file__).parent.parent / "QUICKSTART.md").read_text(encoding="utf-8")
    for needle in ("goes on that manual list", "macOS has not been tested end to end", "your coach",
                   "full error text", "section of `review_for_ai.md`", "**never** the `.env` file",
                   "type `done` in the terminal"):
        assert needle in text, needle


def test_usage_expectations_are_labelled_as_estimates():
    text = (Path(__file__).parent.parent / "QUICKSTART.md").read_text(encoding="utf-8")
    section = text[text.index("## How much your plan covers (an estimate)"):text.index("## Going live")]
    for needle in ("not a promise", "job scored", "application package", "application form",
                   "**Pro, comfortably per day (estimate):**", "**Max (estimate):**"):
        assert needle in section, needle
