import sqlite3

import httpx

KEV_DEFAULT_URL = "http://127.0.0.1:8008"
KEV_DEFAULT_MODEL = "kev-latest"

SHORT_THRESHOLD = 0.6
ACT_THRESHOLD = 0.6
CHANGED_THRESHOLD = 0.4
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


def build_questions() -> dict:
    return {
        "short": {
            "type": "noul",
            "instructions": "Dans sa prochaine réplique, le personnage peut-il se contenter d'une phrase ou deux, sans développement ? 0 = non, 1 = oui, clairement.",
        },
        "changed": {
            "type": "noul",
            "instructions": "Depuis le message le plus récent, quelque chose a-t-il changé (situation, lieu, état du personnage) ? 0 = rien n'a changé, 1 = changement important.",
        },
        "act": {
            "type": "noul",
            "instructions": "Dans sa prochaine réplique, le personnage gagne-t-il à agir plutôt qu'à parler seulement ? 0 = non, 1 = oui, clairement.",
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


def parse_guidance(data: dict) -> dict:
    answers = data.get("answers") or {}
    return {
        "short": _noul(answers.get("short") or {}),
        "changed": _noul(answers.get("changed") or {}),
        "act": _noul(answers.get("act") or {}),
        "usage": data.get("usage"),
        "latency_ms": data.get("latency_ms"),
    }


def guidance_text(guidance: dict) -> str:
    lines: list[str] = []
    short = guidance.get("short")
    changed = guidance.get("changed")
    act = guidance.get("act")
    if short is not None and short >= SHORT_THRESHOLD:
        lines.append("Réponds en une ou deux phrases : pas de développement.")
    if changed is not None and changed <= CHANGED_THRESHOLD:
        lines.append("Rien n'a changé depuis le dernier message : ne redécris ni la scène ni ton état.")
    if act is not None and act >= ACT_THRESHOLD:
        lines.append("Fais agir le personnage : une action concrète plutôt que des mots seuls.")
    if not lines:
        return ""
    lines.append("Ne remplis pas la longueur autorisée : une réponse courte vaut mieux qu'un remplissage.")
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
