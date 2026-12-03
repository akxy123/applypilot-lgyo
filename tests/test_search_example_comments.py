"""The example search config says what the program really does."""

from applypilot import config


def test_comments_match_the_filters():
    text = (config.CONFIG_DIR / "searches.example.yaml").read_text(encoding="utf-8")
    assert "Enforced: a title containing one is" in text
    assert "not accepted just for saying remote" in text
