import json
import re
import sqlite3
from datetime import datetime, timedelta

from .dates_fr import WEEKDAYS_FR
from .schedule import iso_minutes

MUTATOR_VERSION = 2

DAYS_RE = re.compile(r"^([1-7])(,[1-7])*$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def resolve_location_id(locations: dict[str, int], name: str) -> int | None:
    key = str(name or "").strip().lower()
    if key in locations:
        return locations[key]
    return locations.get(re.split(r"\s*\(", key)[0].strip())
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

MUTATION_KINDS = (
    "schedule_override",
    "schedule_add",
    "schedule_remove",
    "location_move",
    "location_create",
    "trait_add",
    "relation_update",
)

MUTATOR_SYSTEM = """Tu es le mutateur d'un monde de roleplay. On te donne l'état du monde, les faits
récents du journal et une consigne. Propose les modifications structurées nécessaires au format
JSON strict :
{"mutations": [ ... ]}
Types possibles :
- {"kind": "schedule_override", "character": "Nom", "date_start": "YYYY-MM-DD", "date_end": "YYYY-MM-DD", "location": "Nom du lieu ou absent", "activity": "texte", "reason": "motif", "start_time": "HH:MM", "end_time": "HH:MM"}
  (start_time/end_time optionnels : pour un événement PONCTUEL du jour (entretien, rendez-vous,
  apéro), donne l'horaire ; sans eux l'exception couvre les journées entières)
- {"kind": "schedule_add", "character": "Nom", "days": "1,3", "start_time": "HH:MM", "end_time": "HH:MM", "location": "Nom du lieu", "activity": "texte"}
- {"kind": "schedule_remove", "character": "Nom", "schedule_id": 123}
- {"kind": "location_move", "character": "Nom", "location": "Nom du lieu existant", "note": "texte"}
- {"kind": "location_create", "name": "Nouveau lieu", "parent": "Lieu parent existant", "description": "texte"}
- {"kind": "trait_add", "character": "Nom", "trait": "blessé, méfiant envers X…", "note_kind": "state"}
  (note_kind optionnel : "state" état durable, "belief" ce qu'il croit, "goal" son but)
- {"kind": "relation_update", "characters": ["NomA", "NomB"], "status": "brouille, amis, amoureux…", "note": "texte"}
Stratégie :
- Un bouleversement TEMPORAIRE (enlèvement, maladie, voyage, disparition) = schedule_override.
  Ne supprime PAS les règles : elles reprendront d'elles-mêmes après date_end.
  Sans lieu connu, omets "location" et mets une activité du type "introuvable".
  date_start = le jour de l'événement (dans les faits récents), date_end = le jour du retour
  indiqué par la consigne, sinon une durée plausible.
- schedule_remove = UNIQUEMENT pour un changement DÉFINITIF (perte d'emploi, déménagement).
- trait_add = l'état durable qui en découle ("enlevée", "blessée", "méfiante") ou, avec
  note_kind "belief"/"goal", une conviction ou un but désormais portés par le personnage.
- relation_update = exige DEUX personnages différents.
- N'écris JAMAIS la durée dans le texte d'un trait_add : elle est déduite automatiquement
  de l'heure du monde. Écris "fatiguée" et non "fatiguée depuis trois jours".
- Dans les notes ("note" de relation_update ou location_move), exprime les durées avec ce
  vocabulaire exact : une minute, quelques minutes, une heure, quelques heures, un jour,
  quelques jours, une semaine, quelques semaines, un mois, quelques mois, une année,
  quelques années (ex. "Rapport tendu depuis quelques jours").
- Un événement planifié annoncé (anniversaire, fête, rendez-vous, invitation) = un
  schedule_override pour l'organisateur ET chaque invité, sur la date de l'événement,
  avec l'activité et le lieu indiqués. Résous les jours relatifs (« samedi ») avec la
  liste "Jours à venir". Si l'heure de l'événement est connue, remplis start_time/end_time
  (l'invité reprend sa vie normale avant et après).
Exemple : « Mira a été enlevée aujourd'hui, absente une semaine » →
{"kind": "schedule_override", "character": "Mira", "date_start": "2087-03-22", "date_end": "2087-03-29", "activity": "introuvable", "reason": "enlèvement"}
Jours : 1=lundi … 7=dimanche. N'invente ni personnage ni lieu : utilise les listes fournies.
Utilise les dates du monde fournies, au format YYYY-MM-DD. Réponds UNIQUEMENT avec le JSON."""


def upcoming_days(world_time: str, count: int = 7) -> list[str]:
    try:
        start = datetime.fromisoformat(world_time).date()
    except ValueError:
        return []
    return [
        f"{WEEKDAYS_FR[(start + timedelta(days=i)).isoweekday()]} {(start + timedelta(days=i)).isoformat()}"
        for i in range(count)
    ]


def parse_mutation_list(text: str) -> list[dict]:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    mutations = data.get("mutations", []) if isinstance(data, dict) else []
    return [m for m in mutations if isinstance(m, dict)]


def build_mutator_messages(
    conn: sqlite3.Connection, instruction: str, world_time: str
) -> list[dict]:
    characters = [
        row["name"] for row in conn.execute("SELECT name FROM characters ORDER BY id").fetchall()
    ]
    locations = [
        row["name"] for row in conn.execute("SELECT name FROM locations ORDER BY id").fetchall()
    ]
    lines = [
        f"Date du monde : {world_time}",
        f"Personnages : {', '.join(characters) or 'aucun'}",
        f"Lieux : {', '.join(locations) or 'aucun'}",
    ]
    positions = [
        f"{row['cname']} est à {row['lname'] or 'lieu inconnu'}"
        for row in conn.execute(
            "SELECT c.name AS cname, l.name AS lname FROM characters c "
            "LEFT JOIN locations l ON l.id = c.current_location_id ORDER BY c.id"
        ).fetchall()
    ]
    if positions:
        lines.append("Positions actuelles : " + "; ".join(positions))
    recent = [
        f"[{row['timestamp_world']}] {row['summary']}"
        for row in conn.execute(
            "SELECT timestamp_world, summary FROM events "
            "WHERE kind IN ('fact', 'mutation', 'skip', 'skip_global') "
            "ORDER BY id DESC LIMIT 8"
        ).fetchall()
    ]
    if recent:
        lines.append("Faits récents du journal :")
        lines.extend(reversed(recent))
    schedules = [
        f"[{row['id']}] {row['cname']} : {row['days']} {row['start_time']}-{row['end_time']} @ {row['lname'] or 'aucun'}"
        for row in conn.execute(
            "SELECT s.id, s.days, s.start_time, s.end_time, c.name AS cname, l.name AS lname "
            "FROM schedules s JOIN characters c ON c.id = s.character_id "
            "LEFT JOIN locations l ON l.id = s.location_id ORDER BY s.id"
        ).fetchall()
    ]
    if schedules:
        lines.append("Emploi du temps :")
        lines.extend(schedules)
    overrides = [
        f"{row['cname']} : du {row['date_start']} au {row['date_end']} ({row['reason'] or row['activity'] or 'exception'})"
        for row in conn.execute(
            "SELECT o.date_start, o.date_end, o.reason, o.activity, c.name AS cname "
            "FROM schedule_overrides o JOIN characters c ON c.id = o.character_id "
            "WHERE o.date_end >= ? ORDER BY o.date_start",
            (world_time[:10],),
        ).fetchall()
    ]
    if overrides:
        lines.append("Overrides actifs :")
        lines.extend(overrides)
    days = upcoming_days(world_time)
    if days:
        lines.append("Jours à venir : " + ", ".join(days))
    lines.append("")
    lines.append(f"Consigne : {instruction}")
    return [
        {"role": "system", "content": MUTATOR_SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]


def move_character_now(
    conn: sqlite3.Connection, character_id: int, location_id: int, when: str, note: str = ""
) -> None:
    conn.execute(
        "UPDATE location_history SET end_time = ? WHERE character_id = ? AND end_time IS NULL",
        (when, character_id),
    )
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time, note) VALUES (?, ?, ?, ?)",
        (character_id, location_id, when, note),
    )
    conn.execute(
        "UPDATE characters SET current_location_id = ? WHERE id = ?",
        (location_id, character_id),
    )


def _record(
    conn: sqlite3.Connection,
    when: str,
    kind: str,
    payload: dict,
    character_ids: str,
    location_id: int | None,
    summary: str,
    source_start: int | None,
    source_end: int | None,
    model: str,
) -> None:
    conn.execute(
        "INSERT INTO mutations (timestamp_world, kind, payload, character_ids, location_id, summary, "
        "applied, source_message_start, source_message_end, model, mutator_version) "
        "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
        (
            when,
            kind,
            json.dumps(payload, ensure_ascii=False),
            character_ids,
            location_id,
            summary,
            source_start,
            source_end,
            model,
            MUTATOR_VERSION,
        ),
    )
    conn.execute(
        "INSERT INTO events (timestamp_world, time_end, kind, character_ids, location_id, summary, importance) "
        "VALUES (?, NULL, 'mutation', ?, ?, ?, 3)",
        (when, character_ids, location_id, summary),
    )


def _name_of(characters: dict[str, int], character_id: int) -> str:
    for name, cid in characters.items():
        if cid == character_id:
            return name.title()
    return f"#{character_id}"


def record_rejected(
    conn: sqlite3.Connection,
    entry: dict,
    when: str,
    reason: str,
    source_start: int | None,
    source_end: int | None,
    model: str,
) -> None:
    conn.execute(
        "INSERT INTO mutations (timestamp_world, kind, payload, summary, applied, "
        "source_message_start, source_message_end, model, mutator_version) "
        "VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?)",
        (
            when,
            str(entry.get("kind") or "invalide"),
            json.dumps(entry, ensure_ascii=False),
            reason,
            source_start,
            source_end,
            model,
            MUTATOR_VERSION,
        ),
    )


def apply_mutation(
    conn: sqlite3.Connection,
    entry: dict,
    characters: dict[str, int],
    locations: dict[str, int],
    when: str,
    source_start: int | None,
    source_end: int | None,
    model: str,
) -> tuple[bool, str]:
    kind = str(entry.get("kind") or "").strip()
    if kind not in MUTATION_KINDS:
        return False, "type de mutation inconnu"

    if kind == "schedule_override":
        cid = characters.get(str(entry.get("character") or "").lower())
        date_start = str(entry.get("date_start") or "")
        date_end = str(entry.get("date_end") or "")
        if cid is None:
            return False, "personnage inconnu"
        if not DATE_RE.match(date_start) or not DATE_RE.match(date_end):
            return False, "dates attendues au format YYYY-MM-DD"
        if date_end < date_start:
            return False, "date_end avant date_start"
        location_id = resolve_location_id(locations, entry.get("location"))
        activity = str(entry.get("activity") or "").strip()
        reason = str(entry.get("reason") or "").strip()
        start_time = str(entry.get("start_time") or "").strip() or None
        end_time = str(entry.get("end_time") or "").strip() or None
        if start_time and not HHMM_RE.match(start_time):
            return False, "start_time attendu au format HH:MM"
        if end_time and not HHMM_RE.match(end_time):
            return False, "end_time attendu au format HH:MM"
        if (start_time is None) != (end_time is None):
            return False, "start_time et end_time doivent être fournis ensemble"
        conn.execute(
            "INSERT INTO schedule_overrides (character_id, date_start, date_end, location_id, activity, reason, start_time, end_time) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, date_start, date_end, location_id, activity, reason, start_time, end_time),
        )
        slot = f" de {start_time} à {end_time}" if start_time and end_time else ""
        summary = (
            f"Emploi du temps de {_name_of(characters, cid)} modifié du {date_start} au {date_end}{slot}"
            + (f" ({reason or activity})" if reason or activity else "")
        )
        _record(conn, when, kind, entry, str(cid), location_id, summary, source_start, source_end, model)
        return True, summary

    if kind == "schedule_add":
        cid = characters.get(str(entry.get("character") or "").lower())
        days = str(entry.get("days") or "")
        start_time = str(entry.get("start_time") or "")
        end_time = str(entry.get("end_time") or "")
        if cid is None:
            return False, "personnage inconnu"
        if not DAYS_RE.match(days):
            return False, "jours attendus au format 1-7 séparés par des virgules"
        if not TIME_RE.match(start_time) or not TIME_RE.match(end_time):
            return False, "horaires attendus au format HH:MM"
        if end_time <= start_time:
            return False, "fin avant début"
        location_id = resolve_location_id(locations, entry.get("location"))
        if location_id is None:
            return False, "lieu inexistant (location_create requis avant)"
        activity = str(entry.get("activity") or "").strip()
        conn.execute(
            "INSERT INTO schedules (character_id, days, start_time, end_time, location_id, activity) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (cid, days, start_time, end_time, location_id, activity),
        )
        summary = f"Nouvelle règle pour {_name_of(characters, cid)} : {days} {start_time}-{end_time}"
        _record(conn, when, kind, entry, str(cid), location_id, summary, source_start, source_end, model)
        return True, summary

    if kind == "schedule_remove":
        cid = characters.get(str(entry.get("character") or "").lower())
        raw_id = entry.get("schedule_id")
        if isinstance(raw_id, list):
            raw_id = raw_id[0] if raw_id else None
        try:
            schedule_id = int(raw_id)
        except (TypeError, ValueError):
            return False, "schedule_id invalide (nombre attendu)"
        rule = conn.execute(
            "SELECT * FROM schedules WHERE id = ? AND character_id = ?", (schedule_id, cid)
        ).fetchone() if cid is not None else None
        if rule is None:
            return False, "règle introuvable pour ce personnage (schedule_id requis)"
        payload = {
            **entry,
            "removed_rule": {
                "days": rule["days"],
                "start_time": rule["start_time"],
                "end_time": rule["end_time"],
                "location_id": rule["location_id"],
                "activity": rule["activity"],
            },
        }
        conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
        summary = f"Règle supprimée pour {_name_of(characters, cid)} (#{schedule_id})"
        _record(conn, when, kind, payload, str(cid), rule["location_id"], summary, source_start, source_end, model)
        return True, summary

    if kind == "location_move":
        cid = characters.get(str(entry.get("character") or "").lower())
        location_id = resolve_location_id(locations, entry.get("location"))
        if cid is None:
            return False, "personnage inconnu"
        if location_id is None:
            return False, "lieu inexistant"
        note = str(entry.get("note") or "").strip()
        move_character_now(conn, cid, location_id, when, note)
        summary = f"{_name_of(characters, cid)} se déplace à {_name_of_location(conn, location_id)}"
        _record(conn, when, kind, entry, str(cid), location_id, summary, source_start, source_end, model)
        return True, summary

    if kind == "location_create":
        name = str(entry.get("name") or "").strip()
        if not name:
            return False, "nom de lieu requis"
        if name.lower() in locations:
            return False, "lieu déjà existant"
        parent_id = locations.get(str(entry.get("parent") or "").lower())
        description = str(entry.get("description") or "").strip()
        cursor = conn.execute(
            "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
            (name, parent_id, description),
        )
        summary = f"Nouveau lieu : {name}"
        _record(conn, when, kind, entry, "", cursor.lastrowid, summary, source_start, source_end, model)
        return True, summary

    if kind == "trait_add":
        cid = characters.get(str(entry.get("character") or "").lower())
        trait = str(entry.get("trait") or "").strip()
        if cid is None:
            return False, "personnage inconnu"
        if not trait:
            return False, "trait requis"
        kind = str(entry.get("note_kind") or "state").strip() or "state"
        conn.execute(
            "INSERT INTO character_traits (character_id, trait, kind, start_time) VALUES (?, ?, ?, ?)",
            (cid, trait, kind, when),
        )
        lead = {"belief": "croit désormais que", "goal": "nouveau but"}.get(kind, "nouveau trait")
        summary = f"{_name_of(characters, cid)} : {lead} « {trait} »"
        _record(conn, when, kind, entry, str(cid), None, summary, source_start, source_end, model)
        return True, summary

    if kind == "relation_update":
        ids = sorted(
            {
                cid
                for cid in (
                    characters.get(str(name).lower()) for name in entry.get("characters", [])
                )
                if cid is not None
            }
        )
        status = str(entry.get("status") or "").strip()
        if len(ids) != 2:
            return False, "il faut exactement deux personnages connus"
        if not status:
            return False, "statut requis"
        when_iso = when
        conn.execute(
            "UPDATE relations SET end_time = ? WHERE end_time IS NULL "
            "AND ((character_a = ? AND character_b = ?) OR (character_a = ? AND character_b = ?))",
            (when_iso, ids[0], ids[1], ids[1], ids[0]),
        )
        note = str(entry.get("note") or "").strip()
        conn.execute(
            "INSERT INTO relations (character_a, character_b, status, start_time, note) VALUES (?, ?, ?, ?, ?)",
            (ids[0], ids[1], status, when_iso, note),
        )
        summary = (
            f"Relation {_name_of(characters, ids[0])}-{_name_of(characters, ids[1])} : {status}"
        )
        _record(conn, when, kind, entry, ",".join(str(i) for i in ids), None, summary, source_start, source_end, model)
        return True, summary

    return False, "type de mutation non géré"


def _name_of_location(conn: sqlite3.Connection, location_id: int) -> str:
    row = conn.execute("SELECT name FROM locations WHERE id = ?", (location_id,)).fetchone()
    return row["name"] if row else f"#{location_id}"
