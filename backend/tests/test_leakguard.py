import pytest
from backend.app.agents.person import _discloses


@pytest.mark.parametrize(
    "private,public,expected",
    [
        ("Chemo Tuesday", "I have chemo tuesday", True),
        ("Chemo Tuesday", "CHEMO on Tuesday", True),
        ("Dialysis", "going to dialysis", True),
        ("Needs a driver", "needs a DRIVER", True),
        (
            "Prefers to keep the appointment on the same day.",
            "I would like to keep the appointment on the same day",
            True,
        ),
        ("Chemo Tuesday", "I can do 16:30", False),
        ("Chemo Tuesday", "Tuesday works for me", False),
        ("Chemo Tuesday", "", False),
        ("", "anything", False),
        ("Ab", "ab", False),
        ("ＡＢＣ", "abc", True),
        ("Dialysis", "predialysis", False),
    ],
)
def test_disclosure_rule(private, public, expected):
    assert _discloses(private, public) is expected


@pytest.mark.parametrize(
    "title,expected",
    [
        ("Ordinary title", "Ordinary title"),
        ("a" * 80, "a" * 80),
        ("a" * 81, "a" * 80),
        (" A\tB\nC\u200bD\x00E ", "A B C D E"),
        ("\n\t\u200b", "Untitled"),
        ("", "Untitled"),
        (42, "42"),
    ],
)
def test_prompt_title(title, expected):
    from backend.app.agents.person import _prompt_title

    assert _prompt_title(title) == expected
