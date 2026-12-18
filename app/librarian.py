import sqlite3
from datetime import datetime
from typing import AsyncIterator

from .dates_fr import format_elapsed
from .facts import add_fact, close_fact
from .json_reply import parse_json_reply
from .mutator import MUTATOR_VERSION, apply_mutation, record_rejected, upcoming_days
from .schedule import iso_minutes

LIBRARIAN_VERSION = 5

LIBRARIAN_SYSTEM = """Tu es l'archiviste d'un monde de roleplay. On te donne les derniers échanges
d'une conversation avec leur date dans le monde. Extrais uniquement les informations durables au
format JSON strict :
{"interactions": [{"characters": ["Nom1", "Nom2"], "start": "YYYY-MM-DDTHH:MM", "end": "YYYY-MM-DDTHH:MM", "location": "Nom du lieu ou null", "summary": "récit factuel de 2 à 3 phrases", "importance": 2}],
 "events": [{"characters": ["Nom1"], "start": "YYYY-MM-DDTHH:MM", "end": null, "summary": "récit factuel de 2 à 3 phrases", "importance": 1}],
 "notes": [{"character": "Nom", "kind": "belief", "content": "texte"}],
 "closes": [],
 "mutations": []}
Règles :
- interactions = échanges notables ENTRE deux personnages ou plus ; events = faits concernant un seul personnage ou le monde.
- Historise : chaque fait durable est enregistré dans SA PROPRE entrée. Ne fusionne pas des
  événements similaires, ne résume pas plusieurs faits en une seule entrée, ne déduis rien
  du passé déjà archivé.
- summary : 2 à 3 phrases factuelles. La première dit ce qui s'est passé (qui, quoi, où).
  Les suivantes ajoutent le contexte utile présent dans les échanges : ce qui a été dit ou
  promis, les conditions, les réactions visibles, ce que cela implique pour la suite.
  Exemple : « Mira a annoncé à Jane qu'elle quittait son poste à la Tour Meridian. Elle a
  expliqué qu'elle se sentait épuisée depuis son enlèvement. Jane lui a proposé de l'héberger
  quelques jours. » Pas un simple intitulé (« départ de Mira »).
- importance : 1 anodin, 2 notable, 3 majeur.
- notes = ce qu'un personnage porte désormais en tête : "belief" (ce qu'il croit vrai ou faux,
  une info apprise, une rumeur), "goal" (un but, un projet, une intention), "state" (son état
  physique ou mental durable : blessé, en fuite, méfiant). Une note par personnage, une à deux
  phrases complètes avec son objet et sa nuance (ex. « croit que Mira a été enlevée par des
  inconnus et craint pour sa vie » plutôt que « inquiétude »).
- closes = les notes et relations listées dans « Notes actuelles » et « Relations actuelles »
  qui ne sont PLUS VRAIES à la fin des échanges. Pour une note : {"character": "Nom",
  "text": "libellé EXACT de la note", "trace": "ce qui reste vrai ensuite, optionnel"}
  (ex. trace : "ancienne étudiante de l'université Volta" ; sans trace, la note est oubliée).
  Pour une relation devenue sans objet (ils ne se fréquentent plus du tout) :
  {"a": "NomA", "b": "NomB"}. Si le statut a seulement CHANGÉ, ne close pas :
  propose une relation_update à la place.
- N'invente rien, n'extrapole pas. Ignore salutations et frivolités. Utilise les dates des messages.
- Garde tout raisonnement bref (quelques lignes au maximum) pour réserver le budget de
  génération au JSON. Réponds avec UN SEUL bloc JSON final : ne montre jamais plusieurs
  versions, ne te corrige pas après coup.
- Réponds UNIQUEMENT avec le JSON, dans un bloc ```json```.

Mutations : si un événement INHABITUEL et DURABLE change la vie d'un personnage (enlèvement,
maladie, nouvel hobby, déménagement, brouille, rupture, perte d'emploi), OU si un événement
planifié est annoncé (anniversaire, fête, rendez-vous, invitation), propose des mutations
dans la liste "mutations". Pour un événement planifié : un schedule_override pour
l'organisateur ET chaque invité, sur la date de l'événement (résous « samedi » avec la liste
"Jours à venir"). Sinon laisse la liste vide. Types possibles :
- {"kind": "schedule_override", "character": "Nom", "date_start": "YYYY-MM-DD", "date_end": "YYYY-MM-DD", "location": "Nom du lieu ou absent", "activity": "texte", "reason": "motif"}
- {"kind": "schedule_add", "character": "Nom", "days": "1,3", "start_time": "HH:MM", "end_time": "HH:MM", "location": "Nom du lieu", "activity": "texte"}
- {"kind": "schedule_remove", "character": "Nom", "schedule_id": 123}
- {"kind": "location_move", "character": "Nom", "location": "Nom du lieu existant", "note": "texte"}
- {"kind": "location_create", "name": "Nouveau lieu", "parent": "Lieu parent existant", "description": "texte"}
- {"kind": "trait_add", "character": "Nom", "trait": "blessé, méfiant envers X…"}
- {"kind": "relation_update", "characters": ["NomA", "NomB"], "status": "brouille, amis, amoureux…", "note": "texte"}
Les jours : 1=lundi … 7=dimanche. Utilise les ids entre crochets pour schedule_remove."""


class LLMStubError(RuntimeError):
    pass


async def _collect(stream: AsyncIterator[str]) -> str:
    parts = []
    async for delta in stream:
        parts.append(delta)
    return "".join(parts)


def _clamp_importance(value) -> int:
    try:
        return max(1, min(3, int(value)))
    except (TypeError, ValueError):
        return 1


def _parse_world_time(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return iso_minutes(datetime.fromisoformat(value))
    except ValueError:
        return None


async def _build_context(conn: sqlite3.Connection, session_id: int) -> tuple[list, list[dict] | None]:
    session = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if session is None:
        raise ValueError("Session inconnue")
    rows = conn.execute(
        "SELECT m.id, m.timestamp_world, m.role, m.content, m.character_id FROM messages m "
        "WHERE m.session_id = ? AND m.id > ? ORDER BY m.id",
        (session_id, session["last_extracted_id"]),
    ).fetchall()
    if not rows:
        return [], None

    characters = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM characters").fetchall()
    }
    persona = conn.execute(
        "SELECT c.name FROM session_characters sc JOIN characters c ON c.id = sc.character_id "
        "WHERE sc.session_id = ? AND c.is_user = 1 LIMIT 1",
        (session_id,),
    ).fetchone()
    roster = ", ".join(name.title() for name in characters)
    locations = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM locations").fetchall()
    }

    lines = [f"Personnages connus : {roster}", f"Lieux connus : {', '.join(name.title() for name in locations)}", ""]
    schedule_lines = [
        f"[{row['id']}] {row['cname']} : {row['days']} {row['start_time']}-{row['end_time']} @ {row['lname'] or 'aucun'}"
        for row in conn.execute(
            "SELECT s.id, s.days, s.start_time, s.end_time, c.name AS cname, l.name AS lname "
            "FROM schedules s JOIN characters c ON c.id = s.character_id "
            "LEFT JOIN locations l ON l.id = s.location_id ORDER BY s.id"
        ).fetchall()
    ]
    if schedule_lines:
        lines.append("Emploi du temps actuels :")
        lines.extend(schedule_lines)
        lines.append("")
    days = upcoming_days(rows[-1]["timestamp_world"])
    if days:
        lines.append(f"Jours à venir : {', '.join(days)}")
        lines.append("")
    open_facts = conn.execute(
        "SELECT c.name AS cname, f.kind, f.text FROM facts f JOIN characters c ON c.id = f.character_id "
        "WHERE f.end_time IS NULL AND f.superseded_by IS NULL AND f.kind IN ('state', 'belief', 'goal') "
        "ORDER BY c.name, f.id"
    ).fetchall()
    if open_facts:
        lines.append("Notes actuelles :")
        lines.extend(f"- {row['cname']} ({row['kind']}) : {row['text']}" for row in open_facts)
        lines.append("")
    open_relations = conn.execute(
        "SELECT ca.name AS aname, cb.name AS bname, r.status FROM relations r "
        "JOIN characters ca ON ca.id = r.character_a JOIN characters cb ON cb.id = r.character_b "
        "WHERE r.end_time IS NULL ORDER BY r.id"
    ).fetchall()
    if open_relations:
        lines.append("Relations actuelles :")
        lines.extend(f"- {row['aname']} — {row['bname']} : {row['status']}" for row in open_relations)
        lines.append("")
    for row in rows:
        if row["role"] == "narrator":
            author = "Narration"
        elif row["role"] == "assistant":
            author = next(
                (name.title() for name, cid in characters.items() if cid == row["character_id"]),
                None,
            )
            if author is None:
                author = next(
                    (
                        name.title()
                        for name, cid in characters.items()
                        if cid == session["character_id"]
                    ),
                    "Personnage",
                )
        elif persona is not None:
            author = persona["name"].title()
        else:
            author = "Utilisateur"
        lines.append(f"[{row['timestamp_world']}] {author} : {row['content']}")
    messages = [
        {"role": "system", "content": LIBRARIAN_SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]
    return messages, rows


def _entries(data: dict, key: str) -> list[dict]:
    return [entry for entry in data.get(key, []) if isinstance(entry, dict)]


def _current_state(conn: sqlite3.Connection, now: str) -> list[dict]:
    current: list[dict] = []
    for row in conn.execute(
        "SELECT c.name AS cname, f.kind, f.text, f.start_time FROM facts f JOIN characters c ON c.id = f.character_id "
        "WHERE f.end_time IS NULL AND f.superseded_by IS NULL AND f.kind IN ('state', 'belief', 'goal') "
        "ORDER BY c.name, f.id"
    ).fetchall():
        current.append(
            {
                "character": row["cname"],
                "kind": row["kind"],
                "text": row["text"],
                "since": format_elapsed(row["start_time"], now) or None,
            }
        )
    for row in conn.execute(
        "SELECT ca.name AS aname, cb.name AS bname, r.status, r.start_time FROM relations r "
        "JOIN characters ca ON ca.id = r.character_a JOIN characters cb ON cb.id = r.character_b "
        "WHERE r.end_time IS NULL ORDER BY r.id"
    ).fetchall():
        current.append(
            {
                "character": f"{row['aname']} — {row['bname']}",
                "kind": "relation",
                "text": row["status"],
                "since": format_elapsed(row["start_time"], now) or None,
            }
        )
    return current


async def propose(conn: sqlite3.Connection, llm, session_id: int, model: str) -> dict:
    messages, rows = await _build_context(conn, session_id)
    empty = {
        "session_id": session_id,
        "processed": 0,
        "current": [],
        "interactions": [],
        "events": [],
        "notes": [],
        "closes": [],
        "mutations": [],
        "raw_reply": "",
    }
    if not messages:
        return empty
    text = await _collect(llm.stream_chat(messages, max_tokens=6144))
    data = parse_json_reply(text)
    return {
        "session_id": session_id,
        "processed": len(rows),
        "last_message_id": rows[-1]["id"],
        "source_start": rows[0]["id"],
        "source_end": rows[-1]["id"],
        "fallback_start": rows[-1]["timestamp_world"],
        "current": _current_state(conn, datetime.fromisoformat(rows[-1]["timestamp_world"])),
        "interactions": _entries(data, "interactions"),
        "events": _entries(data, "events"),
        "notes": _entries(data, "notes"),
        "closes": _entries(data, "closes"),
        "mutations": _entries(data, "mutations"),
        "raw_reply": text,
    }


def apply_proposals(conn: sqlite3.Connection, proposals: dict) -> dict:
    session_id = proposals["session_id"]
    processed = int(proposals.get("processed") or 0)
    last_message_id = proposals.get("last_message_id")
    fallback_start = proposals.get("fallback_start") or ""
    characters = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM characters").fetchall()
    }
    locations = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM locations").fetchall()
    }
    model = proposals.get("model") or ""
    source_start = proposals.get("source_start")
    source_end = proposals.get("source_end")

    created_interactions = 0
    for entry in proposals.get("interactions", []):
        if not isinstance(entry, dict):
            continue
        ids = [characters.get(str(name).lower()) for name in entry.get("characters", [])]
        ids = sorted({cid for cid in ids if cid is not None})
        if len(ids) < 2:
            continue
        start = _parse_world_time(entry.get("start")) or fallback_start
        end = _parse_world_time(entry.get("end"))
        location_name = str(entry.get("location") or "").lower()
        location_id = locations.get(location_name)
        summary = str(entry.get("summary") or "").strip()
        if not summary:
            continue
        conn.execute(
            "INSERT INTO interactions (timestamp_world, time_end, character_ids, location_id, summary, "
            "importance, source_message_start, source_message_end, model, prompt_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (start, end, ",".join(str(i) for i in ids), location_id, summary,
             _clamp_importance(entry.get("importance")), source_start, source_end, model, LIBRARIAN_VERSION),
        )
        created_interactions += 1

    created_events = 0
    for entry in proposals.get("events", []):
        if not isinstance(entry, dict):
            continue
        ids = [characters.get(str(name).lower()) for name in entry.get("characters", [])]
        ids = sorted({cid for cid in ids if cid is not None})
        summary = str(entry.get("summary") or "").strip()
        if not summary or not ids:
            continue
        start = _parse_world_time(entry.get("start")) or fallback_start
        end = _parse_world_time(entry.get("end"))
        add_fact(
            conn,
            summary,
            start,
            kind="fact",
            character_ids=",".join(str(i) for i in ids),
            end_time=end,
            importance=_clamp_importance(entry.get("importance")),
            source_message_start=source_start,
            source_message_end=source_end,
            model=model,
            prompt_version=LIBRARIAN_VERSION,
        )
        created_events += 1

    created_notes = 0
    for entry in proposals.get("notes", []):
        if not isinstance(entry, dict):
            continue
        cid = characters.get(str(entry.get("character") or "").lower())
        content = str(entry.get("content") or "").strip()
        if cid is None or not content:
            continue
        kind = str(entry.get("kind") or "state").strip() or "state"
        add_fact(conn, content, fallback_start, kind=kind, character_id=cid)
        created_notes += 1

    created_closes = 0
    for entry in proposals.get("closes", []):
        if not isinstance(entry, dict):
            continue
        if entry.get("a") or entry.get("b"):
            pair = sorted(
                {
                    cid
                    for cid in (characters.get(str(entry.get(k) or "").lower()) for k in ("a", "b"))
                    if cid is not None
                }
            )
            if len(pair) != 2:
                continue
            current = conn.execute(
                "SELECT id, note FROM relations WHERE end_time IS NULL "
                "AND ((character_a = ? AND character_b = ?) OR (character_a = ? AND character_b = ?))",
                (pair[0], pair[1], pair[1], pair[0]),
            ).fetchone()
            if current is None:
                continue
            note = str(entry.get("note") or "").strip() or current["note"]
            conn.execute(
                "UPDATE relations SET end_time = ?, note = ? WHERE id = ?",
                (fallback_start, note, current["id"]),
            )
            created_closes += 1
            continue
        cid = characters.get(str(entry.get("character") or "").lower())
        text = str(entry.get("text") or "").strip()
        if cid is None or not text:
            continue
        row = conn.execute(
            "SELECT id FROM facts WHERE character_id = ? AND end_time IS NULL AND text = ? "
            "ORDER BY id DESC LIMIT 1",
            (cid, text),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT id FROM facts WHERE character_id = ? AND end_time IS NULL AND text LIKE ? "
                "ORDER BY id DESC LIMIT 1",
                (cid, f"%{text}%"),
            ).fetchone()
        if row is None:
            continue
        close_fact(conn, row["id"], fallback_start)
        trace = str(entry.get("trace") or "").strip()
        if trace:
            add_fact(conn, trace, fallback_start, kind="state", character_id=cid)
        created_closes += 1

    applied_mutations = 0
    rejected: list[dict] = []
    for entry in proposals.get("mutations", []):
        if not isinstance(entry, dict):
            continue
        ok, info = apply_mutation(
            conn,
            entry,
            characters,
            locations,
            fallback_start,
            source_start,
            source_end,
            model,
        )
        if ok:
            applied_mutations += 1
            locations = {
                row["name"].lower(): row["id"]
                for row in conn.execute("SELECT id, name FROM locations").fetchall()
            }
        else:
            record_rejected(conn, entry, fallback_start, info, source_start, source_end, model)
            rejected.append({"entry": entry, "info": info})

    if last_message_id is not None:
        max_id = conn.execute(
            "SELECT MAX(id) FROM messages WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        conn.execute(
            "UPDATE sessions SET last_extracted_id = ? WHERE id = ?",
            (min(int(last_message_id), max_id or 0), session_id),
        )
    conn.commit()
    return {
        "interactions": created_interactions,
        "events": created_events,
        "notes": created_notes,
        "closes": created_closes,
        "mutations": applied_mutations,
        "mutations_rejected": len(rejected),
        "processed": processed,
    }


async def extract(conn: sqlite3.Connection, llm, session_id: int, model: str) -> dict:
    proposals = await propose(conn, llm, session_id, model)
    if proposals["processed"] == 0:
        return {"interactions": 0, "events": 0, "processed": 0}
    proposals["model"] = model
    return apply_proposals(conn, proposals)
