"""The "demonstrate" style ban targets the verb, not the sales noun."""

from applypilot.scoring.validator import validate_cover_letter

BANNED = "Banned phrase(s): demonstrate"


def test_product_demonstrations_are_allowed():
    errors = validate_cover_letter("I ran product demonstrations for Acme Analytics buyers.")["errors"]
    assert not any(BANNED in e for e in errors), errors


def test_the_verb_is_still_banned():
    for text in ("This demonstrates my skill.", "I demonstrated value.", "Demonstrating results daily."):
        assert any(BANNED in e for e in validate_cover_letter(text)["errors"]), text
