import sqlite3
from datetime import datetime

from .dates_fr import format_elapsed, format_world_date
from .facts import query as query_facts
from .schedule import resolve_at, schedule_summary

NOTE_TITLES = {
    "state": "## État actuel",
    "belief": "## Ce que tu sais et crois",
    "goal": "## Tes buts",
}

NOTES_LIMIT = 15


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


def world_state(
    conn: sqlite3.Connection, character: sqlite3.Row, world_time: datetime
) -> dict:
    resolved, activity, _kind = resolve_at(conn, character["id"], world_time)
    location_id = resolved if resolved is not None else character["current_location_id"]
    location_desc: str | None = None
    if location_id is not None:
        row = conn.execute("SELECT description FROM locations WHERE id = ?", (location_id,)).fetchone()
        if row and row["description"]:
            location_desc = row["description"]
    since: str | None = None
    if location_id == character["current_location_id"]:
        row = conn.execute(
            "SELECT start_time FROM location_history WHERE character_id = ? AND end_time IS NULL "
            "ORDER BY id DESC LIMIT 1",
            (character["id"],),
        ).fetchone()
        if row:
            since = format_elapsed(row["start_time"], world_time) or None
    notes: list[dict] = []
    for fact in query_facts(
        conn,
        character_id=character["id"],
        open_only=True,
        limit=NOTES_LIMIT,
    ):
        notes.append(
            {
                "kind": fact["kind"] or "state",
                "text": fact["text"],
                "since": format_elapsed(fact["start_time"], world_time) or None,
            }
        )
    relations: list[dict] = []
    rows = conn.execute(
        "SELECT c.name, r.status, r.start_time, r.note FROM relations r "
        "JOIN characters c ON c.id = CASE WHEN r.character_a = ? THEN r.character_b ELSE r.character_a END "
        "WHERE (r.character_a = ? OR r.character_b = ?) AND r.end_time IS NULL",
        (character["id"], character["id"], character["id"]),
    ).fetchall()
    for row in rows:
        relations.append(
            {
                "name": row["name"],
                "status": row["status"],
                "since": format_elapsed(row["start_time"], world_time) or None,
                "note": row["note"] or None,
            }
        )
    return {
        "identity": {
            "name": character["name"],
            "personality": character["personality"] or "",
            "description": character["description"] or "",
        },
        "date": format_world_date(world_time),
        "location": {
            "id": location_id,
            "path": location_path(conn, location_id),
            "description": location_desc,
            "since": since,
        },
        "activity": activity,
        "notes": notes,
        "relations": relations,
        "routine": schedule_summary(conn, character["id"], world_time) or None,
    }


def render_notes(state: dict) -> list[str]:
    grouped: dict[str, list[str]] = {}
    for note in state["notes"]:
        entry = f"Depuis {note['since']} : {note['text']}" if note["since"] else note["text"]
        grouped.setdefault(note["kind"], []).append(entry)
    sections: list[str] = []
    for kind, title in NOTE_TITLES.items():
        if grouped.get(kind):
            sections.append(title + "\n" + "\n".join(f"- {t}" for t in grouped[kind]) + "\n")
    for kind, values in grouped.items():
        if kind not in NOTE_TITLES and values:
            sections.append(f"## Notes ({kind})\n" + "\n".join(f"- {t}" for t in values) + "\n")
    return sections


def render_relations(state: dict) -> list[str]:
    if not state["relations"]:
        return []
    lines = []
    for relation in state["relations"]:
        suffix = f", depuis {relation['since']}" if relation["since"] else ""
        note = f" — {relation['note']}" if relation.get("note") else ""
        lines.append(f"- {relation['name']} : {relation['status']}{suffix}{note}")
    return ["## Relations\n" + "\n".join(lines) + "\n"]


def render_situation(state: dict) -> str:
    location = state["location"]
    since = f" (depuis {location['since']})" if location["since"] else ""
    situation = (
        "## Situation\n"
        f"Date et heure dans le monde : {state['date']}\n"
        f"Lieu : {location['path']}{since}"
    )
    if state["activity"]:
        situation += f"\nActivité en cours : {state['activity']}"
    if location["description"]:
        situation += f"\n{location['description']}"
    return situation


def render(state: dict) -> str:
    sections = [*render_notes(state), *render_relations(state)]
    if state["routine"]:
        sections.append(f"{state['routine']}\n")
    sections.append(render_situation(state))
    return "\n".join(sections)


def build(conn: sqlite3.Connection, character: sqlite3.Row, world_time: datetime) -> str:
    return render(world_state(conn, character, world_time))
