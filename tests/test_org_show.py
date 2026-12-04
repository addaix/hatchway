"""org_show: the owner's words for a team or department reach `equerry-desk org`, and nothing else does."""

import pytest

from hatchway import decide, load_profile

P = load_profile("claude-ai")


def test_the_tour_and_a_phrase_are_allowed():
    assert decide("equerry-desk org", P).argv == ("equerry-desk", "org")
    d = decide("equerry-desk org 'the business and marketing department'", P)
    assert d.allowed, d.reason
    assert d.argv[-1] == "the business and marketing department"
    assert decide("equerry-desk org vocabulary", P).allowed


@pytest.mark.parametrize(
    "req",
    [
        "equerry-desk org 'marketing; rm -rf ~'",
        "equerry-desk org 'a & b'",
        "equerry-desk org '$(id)'",
        "equerry-desk org --root /etc",
        "equerry-desk org marketing legal",  # one phrase only
        "equerry-desk org ../../etc/passwd",
        "equerry-desk org '" + "x" * 81 + "'",
    ],
)
def test_anything_but_one_plain_phrase_is_refused(req):
    assert not decide(req, P).allowed


def test_the_instructions_send_team_words_to_org_show():
    assert "call org_show with his words" in P.instructions


def test_the_instructions_offer_a_briefing_pack_through_existing_tools():
    text = P.instructions
    assert "offer a briefing pack" in text and "read_handoffs tagged pack" in text
    tools = {r.tool for r in P.rules}
    for name in (
        "message_session",
        "read_handoffs",
        "read_document",
        "org_show",
        "session_recap",
        "read_issue",
    ):
        assert name in tools, name
