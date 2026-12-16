import re
import sqlite3
from datetime import datetime

from .dates_fr import format_elapsed, format_world_date
from .memory import _keywords, format_memories, relevant_memories
from .schedule import resolve_at, schedule_summary

SYSTEM_HEADER = (
    "Tu es le moteur de roleplay. Tu incarnes le personnage indiqué : ne parle "
    "ni n'agis à la place des autres personnages, et ne décris que les paroles, "
    "les gestes et les pensées de ton propre personnage. Réponds en français, "
    "dans le ton du personnage.\n"
)

INCARNATION_NOTE = (
    "## Comment incarner\n"
    "- Prends en compte les informations jusqu'à « # Fin du contexte de la scène » "
    "pour donner des réponses dans le contexte de la scène.\n"
    "- La discussion qui suit peut influencer ou dévier du contexte.\n"
    "- Un but est une aspiration latente : tu ne le poursuis que si la conversation "
    "y conduit naturellement. Sinon, vis ta vie ordinaire et réponds à ce qui se "
    "passe devant toi.\n"
    "- Varie tes réactions : toutes tes répliques ne doivent pas refléter le même trait.\n"
)

CONTEXT_END_MARKER = "# Fin du contexte de la scène"

GENERATION_RESERVE_TOKENS = 2048


def _extract_keywords(text: str) -> set[str]:
    return _keywords(text or "")


def estimate_tokens(text: str, chars_per_token: int) -> int:
    return len(text) // chars_per_token + 1


def get_character(conn: sqlite3.Connection, character_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()


def session_participants(conn: sqlite3.Connection, session_id: int) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT c.* FROM session_characters sc JOIN characters c ON c.id = sc.character_id "
        "WHERE sc.session_id = ? ORDER BY sc.position, c.id",
        (session_id,),
    ).fetchall()
    if rows:
        return list(rows)
    row = conn.execute(
        "SELECT c.* FROM sessions s JOIN characters c ON c.id = s.character_id WHERE s.id = ?",
        (session_id,),
    ).fetchone()
    return [row] if row else []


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


def build_system_prompt(
    conn: sqlite3.Connection,
    character: sqlite3.Row,
    world_time: datetime,
    world_rules: str,
    session_id: int | None = None,
    scene: list[sqlite3.Row] | None = None,
    persona: sqlite3.Row | None = None,
    scene_location: str | None = None,
    max_reply_chars: int = 300,
    variation_notice: str | None = None,
    kev_guide: str | None = None,
) -> str:
    resolved, activity, _kind = resolve_at(conn, character["id"], world_time)
    location_id = resolved if resolved is not None else character["current_location_id"]
    where = location_path(conn, location_id)
    location_desc = ""
    if location_id is not None:
        row = conn.execute("SELECT description FROM locations WHERE id = ?", (location_id,)).fetchone()
        if row and row["description"]:
            location_desc = f"\n{row['description']}"
    sections = [SYSTEM_HEADER]
    sections.append(
        "## Style de réponse\n"
        f"Réponds en au plus {max_reply_chars} caractères. Mêle dialogue et action : "
        "les paroles portent l'essentiel de la réponse, mais le personnage agit aussi — "
        "un geste, un déplacement, une entreprise (en *italiques*, une ligne maximum) "
        "peuvent faire avancer la scène. Une action décrite est accomplie dans la foulée : "
        "n'annonce jamais ce que le personnage va faire ensuite.\n"
        "Varie la structure de tes répliques d'un message à l'autre : commence tantôt par "
        "du dialogue, tantôt par une action brève, tantôt par une phrase courte. Un geste "
        "déjà montré récemment (regarder autour de soi, se rapprocher) n'a pas besoin "
        "d'être redémontré.\n"
    )
    if world_rules.strip():
        sections.append(f"## Règles du monde\n{world_rules.strip()}\n")
    sections.append(
        f"## Personnage à incarner : {character['name']}\n"
        f"Personnalité : {character['personality'] or 'non définie'}\n"
        f"Description : {character['description'] or 'non définie'}\n"
    )
    sections.append(INCARNATION_NOTE)
    traits = conn.execute(
        "SELECT trait, kind, start_time FROM character_traits WHERE character_id = ? AND end_time IS NULL "
        "ORDER BY id DESC LIMIT 15",
        (character["id"],),
    ).fetchall()
    grouped: dict[str, list[str]] = {}
    for t in traits:
        elapsed = format_elapsed(t["start_time"], world_time)
        entry = f"Depuis {elapsed} : {t['trait']}" if elapsed else t["trait"]
        grouped.setdefault(t["kind"] or "state", []).append(entry)
    trait_sections = {
        "state": "## État actuel",
        "belief": "## Ce que tu sais et crois",
        "goal": "## Tes buts",
    }
    for kind, title in trait_sections.items():
        if grouped.get(kind):
            sections.append(title + "\n" + "\n".join(f"- {t}" for t in grouped[kind]) + "\n")
    for kind, values in grouped.items():
        if kind not in trait_sections and values:
            sections.append(
                f"## Notes ({kind})\n" + "\n".join(f"- {t}" for t in values) + "\n"
            )
    relations = conn.execute(
        "SELECT c.name, r.status, r.start_time FROM relations r "
        "JOIN characters c ON c.id = CASE WHEN r.character_a = ? THEN r.character_b ELSE r.character_a END "
        "WHERE (r.character_a = ? OR r.character_b = ?) AND r.end_time IS NULL",
        (character["id"], character["id"], character["id"]),
    ).fetchall()
    if relations:
        lines = []
        for row in relations:
            elapsed = format_elapsed(row["start_time"], world_time)
            suffix = f", depuis {elapsed}" if elapsed else ""
            lines.append(f"- {row['name']} : {row['status']}{suffix}")
        sections.append("## Relations\n" + "\n".join(lines) + "\n")
    routine = schedule_summary(conn, character["id"], world_time)
    if routine:
        sections.append(f"{routine}\n")
    since_move = ""
    if location_id == character["current_location_id"]:
        row = conn.execute(
            "SELECT start_time FROM location_history WHERE character_id = ? AND end_time IS NULL "
            "ORDER BY id DESC LIMIT 1",
            (character["id"],),
        ).fetchone()
        if row:
            elapsed = format_elapsed(row["start_time"], world_time)
            if elapsed:
                since_move = f" (depuis {elapsed})"
    situation = (
        f"## Situation\n"
        f"Date et heure dans le monde : {format_world_date(world_time)}\n"
        f"Lieu : {where}{since_move}"
    )
    if activity:
        situation += f"\nActivité en cours : {activity}"
    situation += location_desc
    sections.append(situation)
    if scene_location:
        sections.append(f"## Lieu de la scène\nLa conversation se déroule à : {scene_location}\n")
    others = [c for c in (scene or []) if c["id"] != character["id"]]
    if persona is not None:
        line = f"L'utilisateur parle en tant que : {persona['name']}"
        persona_desc = (persona["description"] or "").strip()
        if persona_desc:
            if len(persona_desc) > 160:
                persona_desc = persona_desc[:160].rstrip() + "…"
            line += f" — {persona_desc}"
        sections.append(f"## Interlocuteur\n{line}\n")
    if others:
        lines = []
        for other in others:
            desc = (other["description"] or "").strip() or "personnage du monde"
            if len(desc) > 160:
                desc = desc[:160].rstrip() + "…"
            line = f"- {other['name']} : {desc}"
            personality = (other["personality"] or "").strip()
            if personality:
                if len(personality) > 120:
                    personality = personality[:120].rstrip() + "…"
                line += f" — caractère : {personality}"
            relation = conn.execute(
                "SELECT status, start_time FROM relations WHERE end_time IS NULL AND "
                "((character_a = ? AND character_b = ?) OR (character_a = ? AND character_b = ?)) LIMIT 1",
                (character["id"], other["id"], other["id"], character["id"]),
            ).fetchone()
            if relation:
                elapsed = format_elapsed(relation["start_time"], world_time)
                suffix = f", depuis {elapsed}" if elapsed else ""
                line += f" — relation : {relation['status']}{suffix}"
            lines.append(line)
        note = (
            f"## Scène multi-personnages\n"
            f"Tu incarnes UNIQUEMENT {character['name']}. Les personnages suivants sont présents "
            "mais incarnés séparément : ne parle jamais à leur place, ne décris pas leurs "
            "actions ni leurs pensées.\n"
            + "\n".join(lines)
            + "\nDans le transcript, chaque réplique est préfixée par le nom de son auteur. "
            "Ta propre réplique arrive dans la suite de la conversation : réponds SANS la "
            "préfixer par un nom.\n"
        )
        sections.append(note)
    memories = retrieve_memories(conn, character, world_time, location_id, session_id)
    if memories:
        sections.append(memories)
    sections.append(CONTEXT_END_MARKER)
    if variation_notice:
        sections.append(f"{variation_notice}\n")
    if kev_guide:
        sections.append(f"## Guide de réponse\n{kev_guide}\n")
    return "\n".join(sections)


def retrieve_memories(
    conn: sqlite3.Connection,
    character: sqlite3.Row,
    world_time: datetime,
    location_id: int | None,
    session_id: int | None,
) -> str:
    if session_id is None:
        return ""
    rows = conn.execute(
        "SELECT content FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT 10",
        (session_id,),
    ).fetchall()
    context_words: set[str] = set()
    for row in rows:
        context_words |= _extract_keywords(row["content"])
    memories = relevant_memories(
        conn, character["id"], world_time, context_words=context_words, location_id=location_id
    )
    return format_memories(memories)


def strip_speaker_prefix(text: str, names: list[str]) -> str:
    stripped = text.lstrip()
    for name in sorted(names, key=len, reverse=True):
        if stripped.lower().startswith(name.lower()):
            rest = stripped[len(name):]
            if rest.lstrip().startswith(":"):
                return rest.lstrip()[1:].lstrip()
    return text


def build_llm_messages(
    conn: sqlite3.Connection,
    session_id: int,
    system_prompt: str,
    recent_budget_tokens: int,
    chars_per_token: int,
    speaker: str | None = None,
    max_context_tokens: int | None = None,
) -> list[dict]:
    budget = recent_budget_tokens
    if max_context_tokens is not None:
        reserve = estimate_tokens(system_prompt, chars_per_token) + GENERATION_RESERVE_TOKENS
        budget = min(budget, max_context_tokens - reserve)
    budget = max(budget, 0)
    npc_count = sum(1 for p in session_participants(conn, session_id) if not p["is_user"])
    prefix_names = npc_count > 1
    rows = conn.execute(
        "SELECT m.role, m.content, c.name AS char_name FROM messages m "
        "LEFT JOIN characters c ON c.id = m.character_id "
        "WHERE m.session_id = ? ORDER BY m.id DESC",
        (session_id,),
    ).fetchall()
    history: list[dict] = []
    used = 0
    for row in rows:
        cost = estimate_tokens(row["content"], chars_per_token)
        if used + cost > budget:
            break
        content = row["content"]
        if row["role"] == "narrator":
            history.append({"role": "user", "content": f"[Narration] {content}"})
        else:
            if prefix_names and row["char_name"]:
                content = f"{row['char_name']} : {content}"
            history.append({"role": row["role"], "content": content})
        used += cost
    history.reverse()
    messages = [{"role": "system", "content": system_prompt}, *history]
    if speaker:
        messages.append(
            {
                "role": "system",
                "content": (
                    f"Rappel : tu incarnes {speaker}. Réponds uniquement pour {speaker}, "
                    "en ton nom, sans préfixer ta réplique par un nom."
                ),
            }
        )
    return messages
