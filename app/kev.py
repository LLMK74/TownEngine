import sqlite3

import httpx

KEV_DEFAULT_URL = "http://127.0.0.1:8008"
KEV_DEFAULT_MODEL = "kev-latest"

LEVELS = ("none", "light", "medium", "strong")
COMPONENTS = ("dialogue", "scene", "action", "state")
REPEAT_KEYS = ("scene", "state")


def build_state(conn: sqlite3.Connection, session_id: int, limit: int = 8) -> str:
    rows = conn.execute(
        "SELECT m.content, m.role, c.name AS char_name FROM messages m "
        "LEFT JOIN characters c ON c.id = m.character_id "
        "WHERE m.session_id = ? ORDER BY m.id DESC LIMIT ?",
        (session_id, limit),
    ).fetchall()
    return "\n".join(
        f"{row['char_name'] or row['role']} : {row['content']}" for row in reversed(rows)
    )


class KevController:
    def __init__(
        self,
        base_url: str = KEV_DEFAULT_URL,
        model: str = KEV_DEFAULT_MODEL,
        timeout: float = 15.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    async def analyze(self, state: str) -> dict:
        return await ask_kev(self.base_url, self.model, state, timeout=self.timeout)

IMPORTANCE_FACTOR = {"none": 0.15, "light": 0.35, "medium": 0.6, "strong": 0.85}

LEVEL_LABELS = {
    "none": "N'utilise pas cette composante.",
    "light": "Un élément secondaire suffit.",
    "medium": "Développe normalement.",
    "strong": "Élément central de la réponse.",
}
COMPONENT_LABELS = {
    "dialogue": "Dialogue",
    "scene": "Décor",
    "action": "Action",
    "state": "État du personnage",
}


class KevError(RuntimeError):
    pass


def _level_criteria() -> dict:
    return {
        "none": "Aucun besoin",
        "light": "Un élément secondaire",
        "medium": "Développement normal",
        "strong": "Élément central de la réponse",
    }


def build_questions() -> dict:
    return {
        "importance": {
            "type": "choice",
            "instructions": "Quelle est l'importance narrative du moment qui vient dans la scène ?",
            "criteria": _level_criteria(),
        },
        "dialogue": {
            "type": "choice",
            "instructions": "Dans sa prochaine réplique, le personnage doit-il parler ?",
            "criteria": _level_criteria(),
        },
        "scene": {
            "type": "choice",
            "instructions": "Dans sa prochaine réplique, faut-il décrire le décor ou l'ambiance ?",
            "criteria": _level_criteria(),
        },
        "action": {
            "type": "choice",
            "instructions": "Dans sa prochaine réplique, le personnage doit-il accomplir une action physique ?",
            "criteria": _level_criteria(),
        },
        "state": {
            "type": "choice",
            "instructions": "Dans sa prochaine réplique, faut-il exprimer l'état émotionnel ou physique du personnage ?",
            "criteria": _level_criteria(),
        },
        "reveal": {
            "type": "noul",
            "instructions": "La prochaine réplique doit-elle apporter une information nouvelle (révélation, décision, découverte) ?",
        },
        "scene_repeat": {
            "type": "noul",
            "instructions": "Décrire le décor dans la prochaine réplique répéterait-il ce qui a déjà été établi sans évolution ?",
        },
        "state_repeat": {
            "type": "noul",
            "instructions": "Exprimer l'état du personnage dans la prochaine réplique répéterait-il quelque chose de déjà connu sans évolution ?",
        },
    }


def build_payload(state: str, model: str = KEV_DEFAULT_MODEL) -> dict:
    return {"model": model, "state": state, "questions": build_questions()}


def _choice_level(answer: dict) -> str:
    level = str(answer.get("choice", "")).lower()
    return level if level in LEVELS else "none"


def parse_guidance(data: dict, max_reply_chars: int = 300) -> dict:
    answers = data.get("answers") or {}
    importance = _choice_level(answers.get("importance") or {})
    if importance == "none":
        importance = "medium"
    components: dict[str, dict] = {}
    for name in COMPONENTS:
        components[name] = {"level": _choice_level(answers.get(name) or {})}
    for name in REPEAT_KEYS:
        value = (answers.get(f"{name}_repeat") or {}).get("noul")
        components[name]["repeat"] = round(float(value), 2) if isinstance(value, (int, float)) else None
    reveal = (answers.get("reveal") or {}).get("noul")
    target = round(max_reply_chars * IMPORTANCE_FACTOR[importance])
    return {
        "importance": importance,
        "components": components,
        "reveal": round(float(reveal), 2) if isinstance(reveal, (int, float)) else None,
        "target_chars": target,
        "max_chars": min(round(target * 1.6), max_reply_chars),
        "usage": data.get("usage"),
        "latency_ms": data.get("latency_ms"),
    }


def guidance_text(guidance: dict) -> str:
    lines = [f"Importance du moment : {guidance['importance'].upper()}"]
    for name in COMPONENTS:
        component = guidance["components"][name]
        line = f"{COMPONENT_LABELS[name]} : {LEVEL_LABELS[component['level']]}"
        repeat = component.get("repeat")
        if component["level"] != "none" and repeat is not None and repeat >= 0.6:
            line += " Sans répéter ce qui a déjà été établi."
        lines.append(line)
    if all(guidance["components"][name]["level"] == "none" for name in COMPONENTS):
        lines.append("Aucune composante nécessaire : une réplique minimale convient.")
    reveal = guidance.get("reveal")
    if reveal is not None:
        if reveal >= 0.6:
            lines.append("Information nouvelle : apporte-en une (révélation, décision, découverte).")
        else:
            lines.append("Information nouvelle : pas nécessaire.")
    lines.append(
        f"Longueur : vise environ {guidance['target_chars']} caractères "
        f"(maximum {guidance['max_chars']}). Ne remplis pas le budget : une réponse "
        "courte vaut mieux qu'une narration inutile."
    )
    return "\n".join(lines)


async def ask_kev(
    base_url: str,
    model: str,
    state: str,
    timeout: float = 30.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
            response = await client.post(
                f"{base_url.rstrip('/')}/v1/systemone", json=build_payload(state, model)
            )
    except httpx.HTTPError as exc:
        raise KevError(f"Kev injoignable ({base_url}): {exc}") from exc
    if response.status_code != 200:
        raise KevError(f"Kev HTTP {response.status_code}: {response.text[:500]}")
    return response.json()
