from datetime import datetime

from .schedule import describe_plan, iso_minutes

SKIP_SYSTEM = (
    "Tu es le simulateur d'un monde de roleplay. On te donne la période sautée, l'emploi du "
    "temps suivi par chaque personnage et les événements récents. Rédige un court résumé "
    "(3 à 5 phrases, en français, troisième personne) de ce qui s'est passé pendant cette "
    "période : déplacements, activités, rencontres plausibles. Ne réinvente pas d'événement "
    "majeur non suggéré par les données."
)


def recent_events(conn, t0: datetime, t1: datetime, limit: int = 5) -> list[str]:
    t0s, t1s = iso_minutes(t0), iso_minutes(t1)
    rows = conn.execute(
        "SELECT * FROM events WHERE superseded_by IS NULL AND timestamp_world < ? "
        "AND COALESCE(time_end, timestamp_world) > ? ORDER BY timestamp_world DESC LIMIT ?",
        (t1s, t0s, limit),
    ).fetchall()
    lines = []
    for row in rows:
        lines.append(f"- [{row['timestamp_world']}] {row['summary']}")
    return lines


def build_skip_messages(conn, moves: dict[int, list[list]], t0: datetime, t1: datetime) -> list[dict]:
    names = {
        row["id"]: row["name"]
        for row in conn.execute("SELECT id, name FROM characters").fetchall()
    }
    lines = [f"Période : {iso_minutes(t0)} → {iso_minutes(t1)}", ""]
    for character_id, plan in moves.items():
        lines.extend(describe_plan(conn, names.get(character_id, f"#{character_id}"), plan))
    events = recent_events(conn, t0, t1)
    if events:
        lines.append("")
        lines.append("Événements récents :")
        lines.extend(events)
    return [
        {"role": "system", "content": SKIP_SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]


def fallback_summary(conn, moves: dict[int, list[list]]) -> str:
    parts: list[str] = []
    for character_id, plan in moves.items():
        parts.extend(describe_plan(conn, "", plan))
    return ". ".join(part.split(" : ", 1)[-1] for part in parts) if parts else "Rien de notable."
