import sqlite3
from datetime import datetime

from .schedule import resolve_at, schedule_summary

SYSTEM_HEADER = (
    "Tu es le moteur de roleplay. Incarne strictement le personnage indiqué, "
    "ne parle jamais en son nom propre, ne décris jamais ses pensées internes "
    "autres que les siennes. Réponds en français, dans le ton du personnage.\n"
)

WEEKDAYS_FR = {1: "lundi", 2: "mardi", 3: "mercredi", 4: "jeudi", 5: "vendredi", 6: "samedi", 7: "dimanche"}
MONTHS_FR = {
    1: "janvier", 2: "février", 3: "mars", 4: "avril", 5: "mai", 6: "juin",
    7: "juillet", 8: "août", 9: "septembre", 10: "octobre", 11: "novembre", 12: "décembre",
}


def format_world_date(dt: datetime) -> str:
    return (
        f"{WEEKDAYS_FR[dt.isoweekday()]} {dt.day} {MONTHS_FR[dt.month]} {dt.year}, "
        f"{dt.strftime('%H:%M')}"
    )


def estimate_tokens(text: str, chars_per_token: int) -> int:
    return len(text) // chars_per_token + 1


def get_character(conn: sqlite3.Connection, character_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()


def location_path(conn: sqlite3.Connection, location_id: int | None) -> str:
    if location_id is None:
        return "Inconnu"
    parts: list[str] = []
    seen: set[int] = set()
    current = conn.execute("SELECT * FROM locations WHERE id = ?", (location_id,)).fetchone()
    while current is not None and current["id"] not in seen:
        seen.add(current["id"])
        parts.append(current["name"])
        current = (
            conn.execute("SELECT * FROM locations WHERE id = ?", (current["parent_id"],)).fetchone()
            if current["parent_id"] is not None
            else None
        )
    return " > ".join(reversed(parts))


def build_system_prompt(conn: sqlite3.Connection, character: sqlite3.Row, world_time: datetime, world_rules: str) -> str:
    resolved, activity, _kind = resolve_at(conn, character["id"], world_time)
    location_id = resolved if resolved is not None else character["current_location_id"]
    where = location_path(conn, location_id)
    location_desc = ""
    if location_id is not None:
        row = conn.execute("SELECT description FROM locations WHERE id = ?", (location_id,)).fetchone()
        if row and row["description"]:
            location_desc = f"\n{row['description']}"
    sections = [SYSTEM_HEADER]
    if world_rules.strip():
        sections.append(f"## Règles du monde\n{world_rules.strip()}\n")
    sections.append(
        f"## Personnage à incarner : {character['name']}\n"
        f"Personnalité : {character['personality'] or 'non définie'}\n"
        f"Description : {character['description'] or 'non définie'}\n"
    )
    routine = schedule_summary(conn, character["id"])
    if routine:
        sections.append(f"{routine}\n")
    situation = (
        f"## Situation\n"
        f"Date et heure dans le monde : {format_world_date(world_time)}\n"
        f"Lieu : {where}"
    )
    if activity:
        situation += f"\nActivité en cours : {activity}"
    situation += location_desc
    sections.append(situation)
    return "\n".join(sections)


def build_llm_messages(
    conn: sqlite3.Connection,
    session_id: int,
    system_prompt: str,
    recent_budget_tokens: int,
    chars_per_token: int,
) -> list[dict]:
    rows = conn.execute(
        "SELECT role, content FROM messages WHERE session_id = ? ORDER BY id DESC",
        (session_id,),
    ).fetchall()
    history: list[dict] = []
    used = 0
    for row in rows:
        cost = estimate_tokens(row["content"], chars_per_token)
        if used + cost > recent_budget_tokens:
            break
        if row["role"] == "narrator":
            history.append({"role": "user", "content": f"[Narration] {row['content']}"})
        else:
            history.append({"role": row["role"], "content": row["content"]})
        used += cost
    history.reverse()
    return [{"role": "system", "content": system_prompt}, *history]
