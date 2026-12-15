import sqlite3

import httpx

KEV_DEFAULT_URL = "http://127.0.0.1:8008"
KEV_DEFAULT_MODEL = "kev-latest"

LEVELS = ("none", "light", "medium", "strong")
COMPONENTS = ("dialogue", "scene", "action", "state")
REPEAT_KEYS = ("scene", "state")
NOUL_THRESHOLDS = (0.25, 0.55, 0.8)
DEFAULT_IMPORTANCE = 0.5
PROVIDERS = ("kev", "jev")


def build_state(
    conn: sqlite3.Connection, session_id: int, limit: int = 8, up_to_id: int | None = None
) -> str:
    query = (
        "SELECT m.content, m.role, c.name AS char_name FROM messages m "
        "LEFT JOIN characters c ON c.id = m.character_id WHERE m.session_id = ?"
    )
    params: list = [session_id]
    if up_to_id is not None:
        query += " AND m.id <= ?"
        params.append(up_to_id)
    query += " ORDER BY m.id DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(query, params).fetchall()
    return "\n".join(
        f"{row['char_name'] or row['role']} : {row['content']}" for row in reversed(rows)
    )


class KevController:
    def __init__(
        self,
        base_url: str = KEV_DEFAULT_URL,
        model: str = KEV_DEFAULT_MODEL,
        timeout: float = 15.0,
        provider: str = "kev",
    ):
        if provider not in PROVIDERS:
            raise ValueError(f"Fournisseur Kev inconnu : {provider}")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.provider = provider

    async def analyze(self, state: str) -> dict:
        return await ask_kev(
            self.base_url, self.model, state, timeout=self.timeout, provider=self.provider
        )

class KevError(RuntimeError):
    pass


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


def level_for(value: float | None) -> str:
    if value is None:
        return "none"
    if value < NOUL_THRESHOLDS[0]:
        return "none"
    if value < NOUL_THRESHOLDS[1]:
        return "light"
    if value < NOUL_THRESHOLDS[2]:
        return "medium"
    return "strong"


def build_questions() -> dict:
    return {
        "importance": {
            "type": "noul",
            "instructions": "À quel point ce moment est-il important pour la scène ? 0 = anodin, 1 = décisif.",
        },
        "dialogue": {
            "type": "noul",
            "instructions": "À quel point la prochaine réplique doit-elle contenir du dialogue ? 0 = pas du tout, 1 = élément central.",
        },
        "scene": {
            "type": "noul",
            "instructions": "À quel point la prochaine réplique doit-elle décrire le décor ou l'ambiance ? 0 = pas du tout, 1 = élément central.",
        },
        "action": {
            "type": "noul",
            "instructions": "À quel point la prochaine réplique doit-elle contenir une action physique ? 0 = pas du tout, 1 = élément central.",
        },
        "state": {
            "type": "noul",
            "instructions": "À quel point la prochaine réplique doit-elle exprimer l'état émotionnel ou physique du personnage ? 0 = pas du tout, 1 = élément central.",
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


def build_payload(state: str, model: str = KEV_DEFAULT_MODEL, provider: str = "kev") -> dict:
    payload = {"state": state, "questions": build_questions()}
    if provider == "kev":
        payload = {"model": model, **payload}
    return payload


def _noul(answer: dict) -> float | None:
    value = answer.get("noul")
    if isinstance(value, (int, float)):
        return round(min(max(float(value), 0.0), 1.0), 2)
    return None


def parse_guidance(data: dict, max_reply_chars: int = 300) -> dict:
    answers = data.get("answers") or {}
    importance_value = _noul(answers.get("importance") or {})
    if importance_value is None:
        importance_value = DEFAULT_IMPORTANCE
    components: dict[str, dict] = {}
    for name in COMPONENTS:
        value = _noul(answers.get(name) or {})
        components[name] = {"level": level_for(value), "value": value, "repeat": None}
    for name in REPEAT_KEYS:
        components[name]["repeat"] = _noul(answers.get(f"{name}_repeat") or {})
    reveal = _noul(answers.get("reveal") or {})
    target = round(max_reply_chars * (0.15 + 0.7 * importance_value))
    return {
        "importance": level_for(importance_value),
        "importance_value": importance_value,
        "components": components,
        "reveal": reveal,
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
    provider: str = "kev",
) -> dict:
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
            response = await client.post(
                f"{base_url.rstrip('/')}/v1/systemone",
                json=build_payload(state, model, provider),
            )
    except httpx.HTTPError as exc:
        raise KevError(f"Kev injoignable ({base_url}): {exc}") from exc
    if response.status_code != 200:
        raise KevError(f"Kev HTTP {response.status_code}: {response.text[:500]}")
    return response.json()
