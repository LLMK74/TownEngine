import random
import re

SEGMENT_PATTERN = re.compile(r"\*([^*]+)\*|«([^»]+)»")
FIRST_PHRASE_MAX = 90

DIRECTIVES = {
    "action": (
        "commence directement par du dialogue",
        "commence par une phrase courte, sans mise en scène",
    ),
    "dialogue": (
        "commence par une action brève (une ligne en italiques)",
        "commence par une phrase courte, sans geste ritualisé",
    ),
    "plain": (
        "commence directement par du dialogue",
        "commence par une action brève (une ligne en italiques)",
    ),
}


def reply_shape(text: str) -> tuple[str, ...]:
    shape: list[str] = []
    for match in SEGMENT_PATTERN.finditer(text or ""):
        if match.group(1) is not None:
            shape.append("action")
        else:
            shape.append("dialogue")
    return tuple(shape) if shape else ("plain",)


def first_phrase(text: str, max_chars: int = FIRST_PHRASE_MAX) -> str:
    cleaned = (text or "").replace("*", "").replace("«", "").replace("»", "").strip()
    match = re.search(r"^(.*?[.!?]|.+)", cleaned, re.DOTALL)
    phrase = (match.group(1) if match else cleaned).strip()
    if len(phrase) > max_chars:
        phrase = phrase[:max_chars].rstrip() + "…"
    return phrase


def _normalize(text: str) -> str:
    return " ".join(first_phrase(text).lower().split())


def build_variation_notice(texts: list[str], rng: random.Random = random) -> str | None:
    if len(texts) < 3:
        return None
    shapes = [reply_shape(text) for text in texts]
    frozen = len(set(shapes)) == 1
    same_opening = _normalize(texts[-1]) == _normalize(texts[-2])
    if not frozen and not same_opening:
        return None
    opening = shapes[-1][0]
    directive = rng.choice(DIRECTIVES.get(opening, DIRECTIVES["plain"]))
    reasons: list[str] = []
    if frozen:
        shape = " → ".join(shapes[-1])
        reasons.append(
            f"Tes {len(texts)} dernières répliques ont exactement la même forme ({shape})"
        )
    if same_opening:
        reasons.append(f"Tes deux dernières répliques commencent par « {first_phrase(texts[-1])} »")
    return (
        "## Variation\n"
        + " ; ".join(reasons)
        + f". Pour cette réplique uniquement : {directive}."
    )
