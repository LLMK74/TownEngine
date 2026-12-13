import sqlite3
from datetime import datetime, timedelta

from .designer import _parse_json_candidates
from .schedule import describe_plan, iso_minutes

SKIP_SYSTEM = (
    "Tu es le simulateur d'un monde de roleplay. On te donne la période sautée, l'emploi du "
    "temps suivi par chaque personnage et les événements récents. Rédige un court résumé "
    "(3 à 5 phrases, en français, troisième personne) de ce qui s'est passé pendant cette "
    "période. Ne réinvente pas d'événement majeur non suggéré par les données."
    "Ignore la routine (dormir, journée de travail ordinaire, trajets habituels) : ne mentionne "
    "que ce qui sort de l'ordinaire — une rupture de rythme, une absence imprévue, un événement "
    "récent qui a des conséquences, une rencontre entre personnes qui ne se croisent jamais, "
    "ou quelque chose de bien ou de mal qui arrive à un personnage. "
    "Si tout s'est déroulé normalement, dis-le en une phrase au lieu d'énumérer les vies tranquillement."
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
    names = {
        row["id"]: row["name"]
        for row in conn.execute("SELECT id, name FROM characters").fetchall()
    }
    parts: list[str] = []
    for character_id, plan in moves.items():
        stops: list[list] = []
        for start, end, location, _activity, _kind in plan:
            if location is None:
                where = "reste où il était"
            else:
                row = conn.execute("SELECT name FROM locations WHERE id = ?", (location,)).fetchone()
                where = row["name"] if row else "lieu inconnu"
            if stops and stops[-1][0] == where:
                stops[-1][2] = end
            else:
                stops.append([where, start, end])
        if not stops:
            continue
        label = names.get(character_id, f"#{character_id}")
        slots = ", ".join(f"{w} ({s.strftime('%H:%M')}–{e.strftime('%H:%M')})" for w, s, e in stops)
        parts.append(f"{label} : {slots}")
    return ". ".join(parts) if parts else "Rien de notable."


GLOBAL_SYSTEM = """Tu es le narrateur d'un monde de roleplay. On te donne la période simulée,
les déplacements de chaque personnage et les co-présences détectées (personnages au même lieu au
même moment). Réponds en JSON strict :
{"resume": "3 à 5 phrases en français, troisième personne, racontant la période pour le monde entier",
 "interactions": [{"characters": ["Nom1", "Nom2"], "start": "YYYY-MM-DDTHH:MM", "end": "YYYY-MM-DDTHH:MM", "location": "Nom du lieu", "summary": "ce qui s'est dit ou s'est passé", "importance": 1}]}
Règles : une interaction seulement si la co-présence a quelque chose de notable. Une rencontre
est notable si : les deux personnes ne se fréquentent pas habituellement, quelque chose d'inhabituel
ou d'important s'est dit ou s'est passé, un événement récent du journal a des conséquences ici,
ou si quelque chose de bien ou de mal arrive à l'un des personnages (bonne nouvelle, accident,
danger, gain, dispute, aide apportée…).
Deux collègues qui travaillent côte à côte toute la journée ou deux personnes qui dorment au même
endroit ne sont PAS notables. N'invente pas de déplacement.
Sois concis : "resume" en 3 à 5 phrases, chaque "summary" en une à deux phrases. Si les
co-présences sont nombreuses, ne garde que les 12 plus notables (priorité aux importance 2-3).
Réponds UNIQUEMENT avec le JSON."""


def find_copresence(
    moves: dict[int, list[list]], min_minutes: int = 15
) -> list[dict]:
    def merge(meetings: list[dict]) -> list[dict]:
        merged: list[dict] = []
        for meeting in sorted(meetings, key=lambda m: m["start"]):
            if (
                merged
                and merged[-1]["characters"] == meeting["characters"]
                and merged[-1]["location_id"] == meeting["location_id"]
                and meeting["start"] - merged[-1]["end"] <= timedelta(minutes=1)
            ):
                merged[-1]["end"] = max(merged[-1]["end"], meeting["end"])
            else:
                merged.append(dict(meeting))
        return merged

    meetings: list[dict] = []
    character_ids = sorted(moves)
    for i, a in enumerate(character_ids):
        for b in character_ids[i + 1 :]:
            for start_a, end_a, loc_a, _act_a, _kind_a in moves[a]:
                if loc_a is None:
                    continue
                for start_b, end_b, loc_b, _act_b, _kind_b in moves[b]:
                    if loc_b != loc_a:
                        continue
                    start = max(start_a, start_b)
                    end = min(end_a, end_b)
                    if (end - start).total_seconds() >= min_minutes * 60:
                        meetings.append(
                            {"characters": (a, b), "location_id": loc_a, "start": start, "end": end}
                        )
    return merge(meetings)


def build_global_messages(
    conn: sqlite3.Connection,
    moves: dict[int, list[list]],
    meetings: list[dict],
    t0: datetime,
    t1: datetime,
) -> list[dict]:
    names = {
        row["id"]: row["name"]
        for row in conn.execute("SELECT id, name FROM characters").fetchall()
    }
    locations = {
        row["id"]: row["name"]
        for row in conn.execute("SELECT id, name FROM locations").fetchall()
    }
    lines = [f"Période : {iso_minutes(t0)} → {iso_minutes(t1)}", "", "Déplacements :"]
    for character_id, plan in moves.items():
        lines.extend(describe_plan(conn, names.get(character_id, f"#{character_id}"), plan))
    if meetings:
        lines.append("")
        lines.append("Co-présences détectées :")
        for meeting in meetings:
            a, b = meeting["characters"]
            lines.append(
                f"- {names.get(a, a)} et {names.get(b, b)} à "
                f"{locations.get(meeting['location_id'], 'lieu inconnu')} "
                f"de {meeting['start'].strftime('%H:%M')} à {meeting['end'].strftime('%H:%M')}"
            )
    events = recent_events(conn, t0, t1)
    if events:
        lines.append("")
        lines.append("Événements récents :")
        lines.extend(events)
    return [
        {"role": "system", "content": GLOBAL_SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]


def parse_global_reply(text: str) -> tuple[str, list[dict]]:
    data = _parse_json_candidates(text)
    if data is None:
        return "", []
    resume = str(data.get("resume") or "").strip()
    entries = [entry for entry in data.get("interactions", []) if isinstance(entry, dict)]
    return resume, entries


def record_global_interactions(
    conn: sqlite3.Connection,
    entries: list[dict],
    meetings: list[dict],
    model: str,
) -> int:
    from .librarian import LIBRARIAN_VERSION, _clamp_importance, _parse_world_time

    characters = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM characters").fetchall()
    }
    locations = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM locations").fetchall()
    }
    created = 0
    for entry in entries:
        ids = [characters.get(str(name).lower()) for name in entry.get("characters", [])]
        ids = sorted({cid for cid in ids if cid is not None})
        summary = str(entry.get("summary") or "").strip()
        if len(ids) < 2 or not summary:
            continue
        pair = set(ids)
        meeting = next(
            (
                m
                for m in meetings
                if set(m["characters"]) == pair
            ),
            None,
        )
        start = _parse_world_time(entry.get("start")) or (
            iso_minutes(meeting["start"]) if meeting else None
        )
        end = _parse_world_time(entry.get("end")) or (
            iso_minutes(meeting["end"]) if meeting else None
        )
        location_name = str(entry.get("location") or "").lower()
        location_id = locations.get(location_name) or (
            meeting["location_id"] if meeting else None
        )
        conn.execute(
            "INSERT INTO interactions (timestamp_world, time_end, character_ids, location_id, summary, "
            "importance, source_message_start, source_message_end, model, prompt_version) "
            "VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)",
            (start, end, ",".join(str(i) for i in ids), location_id, summary,
             _clamp_importance(entry.get("importance")), model, LIBRARIAN_VERSION),
        )
        created += 1
    return created
