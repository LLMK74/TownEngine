import json
import re
import sqlite3

from .mutator import apply_mutation, record_rejected, resolve_location_id

DESIGNER_VERSION = 2

RESEARCH_SYSTEM = """Tu es l'assistant d'un monde de roleplay. On te donne les grands traits
d'un futur personnage et l'état du monde. Repère ce qui est pertinent pour bien l'intégrer :
personnages à lier (et pourquoi), lieux qui correspondent à sa vie, faits récents du journal
utilisables. Réponds UNIQUEMENT avec le JSON strict : {"notes": "quelques phrases en français"}"""

DESIGNER_SYSTEM = """Tu es l'assistant de création d'un monde de roleplay. On te donne les
grands traits d'un nouveau personnage et l'état du monde. Complète-le et réponds UNIQUEMENT
avec le JSON strict :
{"name": "Prénom", "description": "apparence physique, âge, détails", "personality": "caractère, manies",
"intro": "une à deux phrases pour le journal du monde",
"home": {"name": "Nom du domicile", "parent": "Lieu parent existant ou absent", "description": "texte court"},
"schedules": [{"days": "1,3", "start_time": "HH:MM", "end_time": "HH:MM", "location": "Nom du lieu existant", "activity": "texte"}],
"relations": [{"character": "Nom existant", "status": "collègue, ami, voisin…", "note": "texte court"}],
"occupations": ["son ou ses occupations : travail, rôle dans le monde…"],
"beliefs": ["ce qu'il croit, sait ou se représente (vraies ou fausses)"],
"goals": ["ses buts, projets, intentions"]}
Règles :
- Sois concis : description et personnalité en 2 à 4 phrases, note de relation en une phrase,
  croyance ou but en une phrase, pour tenir dans la place de génération disponible.
- "occupations" : 0 à 2 éléments, une phrase chacun — son ou ses activités principales
  (travail, rôle dans le monde, talent qui le définit) ; liste vide si rien n'est logique.
- "beliefs" et "goals" : 0 à 3 éléments, cohérents avec les grands traits ; liste vide si
  rien de logique.
- Jours : 1=lundi … 7=dimanche. Horaires réalistes et cohérents avec les grands traits.
- Le domicile : si un lieu existant convient, utilise exactement son nom ; sinon crée-le
  avec un parent parmi les lieux existants (un quartier par exemple).
- Les schedules utilisent uniquement des lieux EXISTANTS : travail, activités, retour au
  domicile en dehors. Couvre au minimum le travail et le retour au domicile.
- Les relations lient uniquement des personnages EXISTANTS, cohérentes avec les grands
  traits et les notes du monde (collègues, fréquentation du même bar…). Laisse la liste
  vide si rien n'est logique. "status" : un ou deux mots (collègue, connaissance,
  habitué, ami…) ; mets le détail dans "note".
- "intro" : t'appuie sur les notes du monde quand elles sont fournies, pour ancrer le
  personnage dans ce qui s'est déjà passé.
- N'invente pas d'autre personnage. N'utilise jamais un personnage existant comme domicile
  ou lieu. Réponds UNIQUEMENT avec le JSON."""

DESIGN_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)


def _repair_json(text: str) -> str:
    start = text.find("{")
    if start < 0:
        return ""
    snippet = text[start:]
    stack: list[str] = []
    in_string = False
    escaped = False
    for char in snippet:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]" and stack:
            stack.pop()
    if in_string:
        snippet += '"'
    for opener in reversed(stack):
        snippet += "}" if opener == "{" else "]"
    return snippet


def _parse_json_candidates(text: str) -> dict | None:
    match = DESIGN_JSON_RE.search(text)
    candidates = []
    if match:
        candidates.append(match.group(0))
    repaired = _repair_json(match.group(0) if match else text)
    if repaired:
        candidates.append(repaired)
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def parse_design(text: str) -> dict | None:
    return _parse_json_candidates(text)


def parse_notes(text: str) -> str:
    data = _parse_json_candidates(text)
    if data and isinstance(data.get("notes"), str):
        return data["notes"].strip()
    return ""


def _world_lines(conn: sqlite3.Connection) -> list[str]:
    characters = [
        row["name"] for row in conn.execute("SELECT name FROM characters ORDER BY id").fetchall()
    ]
    locations = [
        f"{row['name']} (dans {row['pname']})" if row["pname"] else row["name"]
        for row in conn.execute(
            "SELECT l.name, p.name AS pname FROM locations l "
            "LEFT JOIN locations p ON p.id = l.parent_id ORDER BY l.id"
        ).fetchall()
    ]
    lines = [
        f"Personnages existants : {', '.join(characters) or 'aucun'}",
        "Lieux existants : " + ("; ".join(locations) or "aucun"),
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
    schedules = [
        f"{row['cname']} : {row['days']} {row['start_time']}-{row['end_time']} @ {row['lname'] or 'aucun'}"
        for row in conn.execute(
            "SELECT s.days, s.start_time, s.end_time, c.name AS cname, l.name AS lname "
            "FROM schedules s JOIN characters c ON c.id = s.character_id "
            "LEFT JOIN locations l ON l.id = s.location_id ORDER BY s.id"
        ).fetchall()
    ]
    if schedules:
        lines.append("Emploi du temps :")
        lines.extend(schedules)
    return lines


def _recent_events(conn: sqlite3.Connection, limit: int = 10) -> list[str]:
    return [
        f"[{row['timestamp_world']}] {row['summary']}"
        for row in conn.execute(
            "SELECT timestamp_world, summary FROM events "
            "WHERE kind IN ('fact', 'mutation', 'skip', 'skip_global') "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    ]


def build_research_messages(
    conn: sqlite3.Connection, instruction: str, world_time: str
) -> list[dict]:
    lines = [f"Date du monde : {world_time}", *_world_lines(conn)]
    recent = _recent_events(conn)
    if recent:
        lines.append("Faits récents du journal :")
        lines.extend(reversed(recent))
    lines.append("")
    lines.append(f"Grands traits du personnage : {instruction}")
    return [
        {"role": "system", "content": RESEARCH_SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]


def build_designer_messages(
    conn: sqlite3.Connection, instruction: str, notes: str = ""
) -> list[dict]:
    lines = [*_world_lines(conn)]
    if notes:
        lines.append("Notes sur le monde : " + notes)
    lines.append("")
    lines.append(f"Grands traits du personnage : {instruction}")
    return [
        {"role": "system", "content": DESIGNER_SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]


def apply_design(
    conn: sqlite3.Connection, proposal: dict, when: str, model: str
) -> tuple[dict | None, str | None]:
    name = str(proposal.get("name") or "").strip()
    if not name:
        return None, "nom requis"
    if conn.execute(
        "SELECT 1 FROM characters WHERE lower(name) = lower(?)", (name,)
    ).fetchone():
        return None, "personnage déjà existant"
    description = str(proposal.get("description") or "").strip()
    personality = str(proposal.get("personality") or "").strip()
    intro = str(proposal.get("intro") or "").strip()
    locations = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM locations").fetchall()
    }
    home = proposal.get("home") if isinstance(proposal.get("home"), dict) else {}
    home_name = str(home.get("name") or "").strip()
    home_id = resolve_location_id(locations, home_name) if home_name else None
    if home_name and home_id is None:
        ok, info = apply_mutation(
            conn,
            {
                "kind": "location_create",
                "name": home_name,
                "parent": str(home.get("parent") or "").strip(),
                "description": str(home.get("description") or f"Domicile de {name}"),
            },
            {},
            locations,
            when,
            None,
            None,
            model,
        )
        if not ok:
            return None, f"domicile : {info}"
        home_id = conn.execute(
            "SELECT id FROM locations WHERE lower(name) = lower(?)", (home_name,)
        ).fetchone()["id"]
    cursor = conn.execute(
        "INSERT INTO characters (name, description, personality, current_location_id, home_location_id) "
        "VALUES (?, ?, ?, ?, ?)",
        (name, description, personality, home_id, home_id),
    )
    character_id = cursor.lastrowid
    if home_id is not None:
        conn.execute(
            "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, ?, ?)",
            (character_id, home_id, when),
        )
    if intro:
        conn.execute(
            "INSERT INTO events (timestamp_world, time_end, kind, character_ids, location_id, summary, importance) "
            "VALUES (?, NULL, 'fact', ?, ?, ?, 2)",
            (when, str(character_id), home_id, intro),
        )
    characters = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM characters").fetchall()
    }
    locations = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM locations").fetchall()
    }
    details: list[str] = []
    rejected: list[str] = []
    for entry in proposal.get("schedules") or []:
        if not isinstance(entry, dict):
            continue
        mutation = {"kind": "schedule_add", "character": name, **entry}
        ok, info = apply_mutation(conn, mutation, characters, locations, when, None, None, model)
        if ok:
            details.append(info)
        else:
            rejected.append(f"schedule : {info}")
            record_rejected(conn, mutation, when, info, None, None, model)
    for entry in proposal.get("relations") or []:
        if not isinstance(entry, dict):
            continue
        mutation = {
            "kind": "relation_update",
            "characters": [name, str(entry.get("character") or "").strip()],
            "status": str(entry.get("status") or "").strip(),
            "note": str(entry.get("note") or "").strip(),
        }
        ok, info = apply_mutation(conn, mutation, characters, locations, when, None, None, model)
        if ok:
            details.append(info)
        else:
            rejected.append(f"relation : {info}")
            record_rejected(conn, mutation, when, info, None, None, model)
    for kind, key, label in (
        ("state", "occupations", "occupation"),
        ("belief", "beliefs", "croit"),
        ("goal", "goals", "nouveau but"),
    ):
        for item in proposal.get(key) or []:
            text = str(item or "").strip()
            if not text:
                continue
            conn.execute(
                "INSERT INTO character_traits (character_id, trait, kind, start_time) VALUES (?, ?, ?, ?)",
                (character_id, text, kind, when),
            )
            details.append(f"{name} : {label} « {text} »")
    return (
        {
            "id": character_id,
            "name": name,
            "home": home_name,
            "details": details,
            "rejected": rejected,
        },
        None,
    )


ADAPTER_VERSION = 2

ADAPTER_SYSTEM = """Tu es l'assistant d'un monde de roleplay. On te donne un personnage EXISTANT
(état actuel complet) et une consigne d'adaptation de l'utilisateur. Produis l'état mis à jour
et réponds UNIQUEMENT avec le JSON strict :
{"name": "nom actuel du personnage, SANS le changer",
"description": "description complète révisée, intégrant la consigne",
"personality": "personnalité complète révisée, intégrant la consigne",
"intro": "une à deux phrases pour le journal du monde, résumant ce qui change",
"home": {"name": "Nom du domicile", "parent": "Lieu parent existant ou absent", "description": "texte court"},
"schedules": [{"days": "1,3", "start_time": "HH:MM", "end_time": "HH:MM", "location": "Nom du lieu existant", "activity": "texte"}],
"relations": [{"character": "Nom existant", "status": "un ou deux mots", "note": "texte court"}],
"occupations": ["nouvelle occupation ou rôle désormais porté par le personnage"],
"beliefs": ["nouvelle croyance ou info désormais portée par le personnage"],
"goals": ["nouveau but ou projet"]}
Règles :
- Sois concis : description et personnalité en 2 à 4 phrases, note de relation en une phrase,
  pour tenir dans la place de génération disponible.
- "occupations", "beliefs" et "goals" : seulement les NOUVEAUX éléments à ajouter (les
  existants sont conservés) ; listes vides si la consigne n'en introduit pas.
- Reprends tout ce qui reste valide : l'emploi du temps renvoyé est la liste COMPLÈTE après
  adaptation (règles conservées + modifiées + nouvelles). Ne supprime une règle que si la
  consigne le demande.
- Jours : 1=lundi … 7=dimanche. Les schedules utilisent uniquement des lieux EXISTANTS ;
  le domicile peut être créé s'il change.
- Les relations ne lient que des personnages EXISTANTS ; inclus seulement celles à créer ou
  mettre à jour.
- Ne renomme jamais le personnage. N'invente pas d'autre personnage.
- Réponds UNIQUEMENT avec le JSON."""


def build_adapter_messages(
    conn: sqlite3.Connection,
    character: sqlite3.Row,
    instruction: str,
    notes: str = "",
) -> list[dict]:
    lines = [*_world_lines(conn)]
    if notes:
        lines.append("Notes sur le monde : " + notes)
    lines.append("")
    lines.append(f"Personnage à adapter : {character['name']}")
    lines.append(f"Description actuelle : {character['description'] or 'non définie'}")
    lines.append(f"Personnalité actuelle : {character['personality'] or 'non définie'}")
    if character["home_location_id"] is not None:
        home = conn.execute(
            "SELECT name FROM locations WHERE id = ?", (character["home_location_id"],)
        ).fetchone()
        if home:
            lines.append(f"Domicile actuel : {home['name']}")
    schedules = [
        f"[{row['id']}] {row['days']} {row['start_time']}-{row['end_time']} @ {row['lname'] or 'aucun'} — {row['activity']}"
        for row in conn.execute(
            "SELECT s.id, s.days, s.start_time, s.end_time, s.activity, l.name AS lname "
            "FROM schedules s LEFT JOIN locations l ON l.id = s.location_id "
            "WHERE s.character_id = ? ORDER BY s.id",
            (character["id"],),
        ).fetchall()
    ]
    if schedules:
        lines.append("Emploi du temps actuel :")
        lines.extend(schedules)
    traits = [
        row["trait"]
        for row in conn.execute(
            "SELECT trait FROM character_traits WHERE character_id = ? AND end_time IS NULL "
            "AND (kind = 'state' OR kind IS NULL) "
            "ORDER BY id DESC LIMIT 5",
            (character["id"],),
        ).fetchall()
    ]
    if traits:
        lines.append("État actuel : " + ", ".join(traits))
    for key, kind in (("Croyances actuelles", "belief"), ("Buts actuels", "goal")):
        values = [
            row["trait"]
            for row in conn.execute(
                "SELECT trait FROM character_traits WHERE character_id = ? AND end_time IS NULL "
                "AND kind = ? ORDER BY id DESC LIMIT 5",
                (character["id"], kind),
            ).fetchall()
        ]
        if values:
            lines.append(f"{key} : " + " ; ".join(values))
    lines.append("")
    lines.append(f"Consigne d'adaptation : {instruction}")
    return [
        {"role": "system", "content": ADAPTER_SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]


def apply_adaptation(
    conn: sqlite3.Connection, character_id: int, proposal: dict, when: str, model: str
) -> tuple[dict | None, str | None]:
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
    if character is None:
        return None, "personnage inconnu"
    description = str(proposal.get("description") or "").strip()
    personality = str(proposal.get("personality") or "").strip()
    if description:
        conn.execute("UPDATE characters SET description = ? WHERE id = ?", (description, character_id))
    if personality:
        conn.execute("UPDATE characters SET personality = ? WHERE id = ?", (personality, character_id))
    locations = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM locations").fetchall()
    }
    home = proposal.get("home") if isinstance(proposal.get("home"), dict) else {}
    home_name = str(home.get("name") or "").strip()
    if home_name:
        home_id = resolve_location_id(locations, home_name)
        if home_id is None:
            ok, info = apply_mutation(
                conn,
                {
                    "kind": "location_create",
                    "name": home_name,
                    "parent": str(home.get("parent") or "").strip(),
                    "description": str(home.get("description") or f"Domicile de {character['name']}"),
                },
                {},
                locations,
                when,
                None,
                None,
                model,
            )
            if not ok:
                return None, f"domicile : {info}"
            home_id = conn.execute(
                "SELECT id FROM locations WHERE lower(name) = lower(?)", (home_name,)
            ).fetchone()["id"]
        conn.execute(
            "UPDATE characters SET home_location_id = ? WHERE id = ?", (home_id, character_id)
        )
    conn.execute("DELETE FROM schedules WHERE character_id = ?", (character_id,))
    characters = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM characters").fetchall()
    }
    locations = {
        row["name"].lower(): row["id"]
        for row in conn.execute("SELECT id, name FROM locations").fetchall()
    }
    details: list[str] = []
    rejected: list[str] = []
    for entry in proposal.get("schedules") or []:
        if not isinstance(entry, dict):
            continue
        mutation = {"kind": "schedule_add", "character": character["name"], **entry}
        ok, info = apply_mutation(conn, mutation, characters, locations, when, None, None, model)
        if ok:
            details.append(info)
        else:
            rejected.append(f"schedule : {info}")
            record_rejected(conn, mutation, when, info, None, None, model)
    for entry in proposal.get("relations") or []:
        if not isinstance(entry, dict):
            continue
        mutation = {
            "kind": "relation_update",
            "characters": [character["name"], str(entry.get("character") or "").strip()],
            "status": str(entry.get("status") or "").strip(),
            "note": str(entry.get("note") or "").strip(),
        }
        ok, info = apply_mutation(conn, mutation, characters, locations, when, None, None, model)
        if ok:
            details.append(info)
        else:
            rejected.append(f"relation : {info}")
            record_rejected(conn, mutation, when, info, None, None, model)
    for kind, key, label in (
        ("state", "occupations", "occupation"),
        ("belief", "beliefs", "croit"),
        ("goal", "goals", "nouveau but"),
    ):
        for item in proposal.get(key) or []:
            text = str(item or "").strip()
            if not text:
                continue
            conn.execute(
                "INSERT INTO character_traits (character_id, trait, kind, start_time) VALUES (?, ?, ?, ?)",
                (character_id, text, kind, when),
            )
            details.append(f"{character['name']} : {label} « {text} »")
    intro = str(proposal.get("intro") or "").strip()
    if intro:
        conn.execute(
            "INSERT INTO events (timestamp_world, time_end, kind, character_ids, location_id, summary, importance) "
            "VALUES (?, NULL, 'fact', ?, NULL, ?, 2)",
            (when, str(character_id), intro),
        )
    return (
        {
            "id": character_id,
            "name": character["name"],
            "details": details,
            "rejected": rejected,
        },
        None,
    )
