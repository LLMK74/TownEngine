import asyncio
import json

from app.db import connect, init_world_state
from app.librarian import extract


class ScriptedLLM:
    def __init__(self, reply):
        self.reply = reply

    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        yield self.reply


def make_world(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-22T08:00")
    bar = conn.execute("INSERT INTO locations (name) VALUES ('Bar Le Zinc')").lastrowid
    city = conn.execute(
        "INSERT INTO locations (name, parent_id) VALUES ('Quartier des Lilas', NULL)"
    ).lastrowid
    mira = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Mira', ?)", (bar,)
    ).lastrowid
    tom = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Tom', ?)", (bar,)
    ).lastrowid
    rule = conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, location_id, activity) "
        "VALUES (?, '1,2,3,4,5', '10:00', '18:00', ?, 'travail')",
        (mira, bar),
    ).lastrowid
    session = conn.execute("INSERT INTO sessions (character_id) VALUES (?)", (mira,)).lastrowid
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content) "
        "VALUES (?, '2087-03-22T10:30', 'user', 'Le récit continue.')",
        (session,),
    )
    conn.commit()
    return conn, mira, tom, bar, city, rule, session


def test_mutation_schedule_override_applied(tmp_path):
    conn, mira, tom, bar, city, rule, session = make_world(tmp_path)
    reply = json.dumps(
        {
            "interactions": [],
            "events": [],
            "mutations": [
                {
                    "kind": "schedule_override",
                    "character": "Mira",
                    "date_start": "2087-03-22",
                    "date_end": "2087-03-29",
                    "activity": "introuvable",
                    "reason": "enlèvement",
                }
            ],
        }
    )
    result = asyncio.run(extract(conn, ScriptedLLM(reply), session, "local"))
    assert result["mutations"] == 1
    row = conn.execute("SELECT * FROM schedule_overrides").fetchone()
    assert row["character_id"] == mira
    assert row["reason"] == "enlèvement"
    assert conn.execute("SELECT COUNT(*) FROM mutations").fetchone()[0] == 1
    assert conn.execute("SELECT kind FROM facts WHERE kind = 'mutation'").fetchone()


def test_mutation_unknown_character_skipped(tmp_path):
    conn, mira, tom, bar, city, rule, session = make_world(tmp_path)
    reply = json.dumps(
        {
            "interactions": [],
            "events": [],
            "mutations": [
                {"kind": "trait_add", "character": "Inconnu", "trait": "blessé"},
                {"kind": "trait_add", "character": "Mira", "trait": "méfiante"},
                {"kind": "bad_kind", "character": "Mira"},
            ],
        }
    )
    result = asyncio.run(extract(conn, ScriptedLLM(reply), session, "local"))
    assert result["mutations"] == 1
    traits = conn.execute("SELECT text FROM facts WHERE character_id IS NOT NULL").fetchall()
    assert [t["text"] for t in traits] == ["méfiante"]


def test_mutation_location_move_and_create(tmp_path):
    conn, mira, tom, bar, city, rule, session = make_world(tmp_path)
    reply = json.dumps(
        {
            "interactions": [],
            "events": [],
            "mutations": [
                {
                    "kind": "location_create",
                    "name": "Salle de sport",
                    "parent": "Quartier des Lilas",
                    "description": "Petite salle municipale",
                },
                {"kind": "location_move", "character": "Tom", "location": "Salle de sport"},
            ],
        }
    )
    result = asyncio.run(extract(conn, ScriptedLLM(reply), session, "local"))
    assert result["mutations"] == 2
    salle = conn.execute(
        "SELECT * FROM locations WHERE name = 'Salle de sport'"
    ).fetchone()
    assert salle["parent_id"] == city
    assert conn.execute(
        "SELECT current_location_id FROM characters WHERE id = ?", (tom,)
    ).fetchone()[0] == salle["id"]
    open_row = conn.execute(
        "SELECT location_id, end_time FROM location_history WHERE character_id = ? AND end_time IS NULL",
        (tom,),
    ).fetchone()
    assert open_row["location_id"] == salle["id"]


def test_mutation_schedule_remove_keeps_payload(tmp_path):
    conn, mira, tom, bar, city, rule, session = make_world(tmp_path)
    reply = json.dumps(
        {
            "interactions": [],
            "events": [],
            "mutations": [
                {"kind": "schedule_remove", "character": "Mira", "schedule_id": rule}
            ],
        }
    )
    result = asyncio.run(extract(conn, ScriptedLLM(reply), session, "local"))
    assert result["mutations"] == 1
    assert conn.execute("SELECT COUNT(*) FROM schedules").fetchone()[0] == 0
    payload = json.loads(
        conn.execute("SELECT payload FROM mutations").fetchone()[0]
    )
    assert payload["removed_rule"]["start_time"] == "10:00"


def test_mutation_schedule_add_validates(tmp_path):
    conn, mira, tom, bar, city, rule, session = make_world(tmp_path)
    reply = json.dumps(
        {
            "interactions": [],
            "events": [],
            "mutations": [
                {
                    "kind": "schedule_add",
                    "character": "Mira",
                    "days": "2",
                    "start_time": "19:00",
                    "end_time": "21:00",
                    "location": "Salle inconnue",
                    "activity": "karaté",
                },
                {
                    "kind": "schedule_add",
                    "character": "Mira",
                    "days": "9",
                    "start_time": "19:00",
                    "end_time": "21:00",
                    "location": "Bar Le Zinc",
                },
                {
                    "kind": "schedule_add",
                    "character": "Mira",
                    "days": "2",
                    "start_time": "19:00",
                    "end_time": "18:00",
                    "location": "Bar Le Zinc",
                },
                {
                    "kind": "schedule_add",
                    "character": "Mira",
                    "days": "2",
                    "start_time": "19:00",
                    "end_time": "21:00",
                    "location": "Bar Le Zinc",
                    "activity": "karaté",
                },
            ],
        }
    )
    result = asyncio.run(extract(conn, ScriptedLLM(reply), session, "local"))
    assert result["mutations"] == 1
    rules = conn.execute("SELECT * FROM schedules").fetchall()
    assert len(rules) == 2
    assert rules[-1]["activity"] == "karaté"


def test_mutation_relation_update(tmp_path):
    conn, mira, tom, bar, city, rule, session = make_world(tmp_path)
    reply = json.dumps(
        {
            "interactions": [],
            "events": [],
            "mutations": [
                {
                    "kind": "relation_update",
                    "characters": ["Mira", "Tom"],
                    "status": "brouille",
                    "note": "Dispute au bar",
                }
            ],
        }
    )
    result = asyncio.run(extract(conn, ScriptedLLM(reply), session, "local"))
    assert result["mutations"] == 1
    rel = conn.execute("SELECT * FROM relations").fetchone()
    assert rel["status"] == "brouille"
    assert rel["end_time"] is None

    reply2 = json.dumps(
        {
            "interactions": [],
            "events": [],
            "mutations": [
                {
                    "kind": "relation_update",
                    "characters": ["Tom", "Mira"],
                    "status": "réconciliés",
                }
            ],
        }
    )
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content) "
        "VALUES (?, '2087-03-22T11:30', 'user', 'La suite.')",
        (session,),
    )
    conn.commit()
    asyncio.run(extract(conn, ScriptedLLM(reply2), session, "local"))
    rows = conn.execute("SELECT * FROM relations ORDER BY id").fetchall()
    assert rows[0]["end_time"] == "2087-03-22T11:30"
    assert rows[1]["status"] == "réconciliés"


def test_prompt_includes_traits_and_relations(tmp_path):
    from datetime import datetime

    from app.prompt import build_system_prompt

    conn, mira, tom, bar, city, rule, session = make_world(tmp_path)
    conn.execute(
        "INSERT INTO facts (character_id, text, start_time) VALUES (?, 'méfiante', '2087-03-22T10:00')",
        (mira,),
    )
    conn.execute(
        "INSERT INTO relations (character_a, character_b, status, start_time) VALUES (?, ?, 'brouille', '2087-03-22T10:00')",
        (mira, tom),
    )
    conn.commit()
    prompt = build_system_prompt(conn, conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone(), datetime.fromisoformat("2087-03-22T10:00"), "")
    assert "méfiante" in prompt
    assert "Tom : brouille" in prompt


def test_librarian_input_lists_schedules_with_ids(tmp_path):
    conn, mira, tom, bar, city, rule, session = make_world(tmp_path)

    class CaptureLLM:
        async def stream_chat(self, messages, max_tokens=1024, **kwargs):
            capture.append(messages[1]["content"])
            yield "{}"

    capture = []
    asyncio.run(extract(conn, CaptureLLM(), session, "local"))
    assert f"[{rule}] Mira : 1,2,3,4,5 10:00-18:00" in capture[0]


def test_rejections_recorded_with_reasons(tmp_path):
    conn, mira, tom, bar, city, rule, session = make_world(tmp_path)
    reply = json.dumps(
        {
            "interactions": [],
            "events": [],
            "mutations": [
                {"kind": "schedule_remove", "character": "Mira", "schedule_id": [rule]},
                {"kind": "relation_update", "characters": ["Mira"], "status": "disparue"},
            ],
        }
    )
    result = asyncio.run(extract(conn, ScriptedLLM(reply), session, "local"))
    assert result["mutations"] == 1
    assert result["mutations_rejected"] == 1
    assert conn.execute("SELECT COUNT(*) FROM schedules").fetchone()[0] == 0
    rejected = conn.execute(
        "SELECT kind, summary FROM mutations WHERE applied = 0"
    ).fetchone()
    assert rejected["kind"] == "relation_update"
    assert "deux personnages" in rejected["summary"]


def test_mutate_endpoint(tmp_path):
    from dataclasses import replace as dc_replace
    from pathlib import Path

    from app.config import Config
    from app.main import create_app
    from fastapi.testclient import TestClient

    class MutatorLLM:
        def __init__(self):
            self.calls = []

        async def stream_chat(self, messages, max_tokens=1024, **kwargs):
            self.calls.append(messages)
            yield json.dumps(
                {
                    "mutations": [
                        {
                            "kind": "schedule_override",
                            "character": "Mira",
                            "date_start": "2087-03-22",
                            "date_end": "2087-03-29",
                            "reason": "enlèvement",
                        },
                        {"kind": "trait_add", "character": "Fantôme", "trait": "invisible"},
                    ]
                }
            )

    config = Config(
        llm_url="http://localhost:5001",
        llm_model="local",
        world_start_time="2087-03-22T08:00",
        minutes_per_message=0,
        recent_budget_tokens=4096,
        chars_per_token=4,
        server_host="127.0.0.1",
        server_port=8420,
        base_dir=tmp_path,
    )
    llm = MutatorLLM()
    client = TestClient(create_app(config, llm=llm))
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]

    response = client.post(
        "/api/mutate",
        json={"instruction": "Mira est enlevée jusqu'au 29 mars, elle ne travaille plus."},
    )
    assert response.status_code == 200
    data = response.json()
    assert len(data["applied"]) == 1
    assert "enlèvement" in data["applied"][0]
    assert len(data["rejected"]) == 1

    row = client.get("/api/state").json()
    assert any(c["name"] == "Mira" for c in row["characters"])
    assert "Date du monde" in llm.calls[0][1]["content"]
    assert "enlevée" in llm.calls[0][1]["content"]

    assert (
        client.post("/api/mutate", json={"instruction": "x", "session_id": 999}).status_code
        == 404
    )


def test_mutator_context_includes_recent_events_and_positions(tmp_path):
    from app.mutator import build_mutator_messages

    conn, mira, tom, bar, city, rule, session = make_world(tmp_path)
    conn.execute(
        "INSERT INTO facts (start_time, kind, character_ids, text) "
        "VALUES ('2087-03-22T16:46', 'fact', ?, 'Mira a été enlevée par deux hommes cagoulés')",
        (str(mira),),
    )
    conn.commit()
    messages = build_mutator_messages(conn, "Elle est absente une semaine", "2087-03-22T17:00")
    user = messages[1]["content"]
    assert "Mira a été enlevée" in user
    assert "Mira est à Bar Le Zinc" in user
    assert "TEMPORAIRE" in messages[0]["content"]
    assert "DÉFINITIF" in messages[0]["content"]


def test_upcoming_days_resolves_weekdays(tmp_path):
    from app.mutator import upcoming_days

    days = upcoming_days("2087-03-22T16:48")
    assert days[0] == "samedi 2087-03-22"
    assert days[-1] == "vendredi 2087-03-28"
    assert len(days) == 7
