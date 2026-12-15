import random

from app.variation import build_variation_notice, first_phrase, reply_shape

SAME_SHAPE = [
    "*Jason laisse échapper un sifflement, les yeux écarquillés.* « Waouh, Jay ! » *Il jette un regard furtif.*",
    "*Jason reste pétrifié, le regard oscillant.* « Tu ne fais pas les choses à moitié ! » *Il se racle la gorge.*",
    "*Jason passe une main dans ses cheveux, décontenancé.* « Direct dans le vif, carrément. » *Il se rapproche.*",
]


def test_reply_shape_parses_segments():
    text = "*Il hoche la tête.* « Salut. » *Il se lève.*"
    assert reply_shape(text) == ("action", "dialogue", "action")


def test_reply_shape_plain_when_no_markers():
    assert reply_shape("Il hoche la tête et s'en va.") == ("plain",)
    assert reply_shape("") == ("plain",)


def test_first_phrase_cuts_at_sentence_end():
    assert first_phrase("*Jason siffle.* « Waouh ! »") == "Jason siffle."


def test_notice_requires_three_replies():
    assert build_variation_notice(SAME_SHAPE[:2]) is None


def test_notice_none_when_shapes_vary():
    texts = [
        "*Il siffle.* « Waouh ! »",
        "« Bon, écoute. » *Il se lève.*",
        "*Il hoche la tête.* « D'accord. » *Il part.* « À demain. »",
    ]
    assert build_variation_notice(texts) is None


def test_notice_triggers_on_frozen_shape():
    notice = build_variation_notice(SAME_SHAPE, rng=random.Random(0))
    assert notice is not None
    assert notice.startswith("## Variation")
    assert "même forme" in notice
    assert "action → dialogue → action" in notice
    assert "Pour cette réplique uniquement" in notice


def test_notice_triggers_on_identical_openings():
    texts = [
        "*Il siffle.* « Waouh ! »",
        "*Il siffle.* « Encore ! »",
        "*Il siffle.* « Bravo. » *Il s'assoit.*",
    ]
    notice = build_variation_notice(texts, rng=random.Random(0))
    assert notice is not None
    assert "commencent par" in notice
    assert "Il siffle." in notice


def test_directive_avoids_recommending_current_opening():
    for _ in range(30):
        notice = build_variation_notice(SAME_SHAPE, rng=random.Random())
        assert "commence directement par du dialogue" in notice or "phrase courte" in notice
