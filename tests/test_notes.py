import json
from datetime import datetime

from fastapi.testclient import TestClient

from app.config import Config
from app.db import connect, init_world_state
from app.designer import apply_design
from app.librarian import extract
from app.main import create_app
from app.mutator import apply_mutation
from app.prompt import build_system_prompt


class FakeLLM:
    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        yield "{}"


def make_client(tmp_path):
    config = Config(
        llm_url="http://localhost:5001",
        llm_model="local",
        world_start_time="2087-03-16T08:00",
        minutes_per_message=2,
        recent_budget_tokens=4096,
        chars_per_token=4,
        server_host="127.0.0.1",
        server_port=8420,
        base_dir=tmp_path,
    )
    return TestClient(create_app(config, llm=FakeLLM()))


def seed(client):
    home = client.post("/api/locations", json={"name": "Studio de Mira"}).json()["id"]
    mira = client.post("/api/characters", json={"name": "Mira", "location_id": home}).json()["id"]
    return mira, home


def test_traits_crud(tmp_path):
    client = make_client(tmp_path)
    mira, _ = seed(client)
    assert client.get(f"/api/characters/{mira}/traits").json() == []
    created = client.post(
        f"/api/characters/{mira}/traits",
        json={"trait": "croit que Mira a été enlevée", "kind": "belief"},
    )
    assert created.status_code == 200
    notes = client.get(f"/api/characters/{mira}/traits").json()
    assert len(notes) == 1
    assert notes[0]["kind"] == "belief"
    default = client.post(f"/api/characters/{mira}/traits", json={"trait": "fatiguée"})
    assert default.status_code == 200
    notes = client.get(f"/api/characters/{mira}/traits").json()
    assert [n["kind"] for n in notes] == ["belief", "state"]
    trait_id = notes[0]["id"]
    edited = client.put(
        f"/api/traits/{trait_id}",
        json={"trait": "croit que tout va bien", "kind": "belief"},
    )
    assert edited.status_code == 200
    notes = client.get(f"/api/characters/{mira}/traits").json()
    assert notes[0]["trait"] == "croit que tout va bien"
    assert notes[0]["kind"] == "belief"
    assert client.put(f"/api/traits/{9999}", json={"trait": "x"}).status_code == 404
    assert client.delete(f"/api/traits/{trait_id}").status_code == 200
    remaining = client.get(f"/api/characters/{mira}/traits").json()
    assert [n["trait"] for n in remaining] == ["fatiguée"]
    assert client.delete(f"/api/traits/{trait_id}").status_code == 404


def test_character_history_merges_events_interactions_moves(tmp_path):
    client = make_client(tmp_path)
    mira, home = seed(client)
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    client.post(
        f"/api/characters/{mira}/move",
        json={"location_id": bar, "reason": "apéro du vendredi"},
    )
    conn = client.app.state.conn
    conn.execute(
        "INSERT INTO facts (start_time, kind, character_ids, text, importance) "
        "VALUES ('2087-03-16T10:00', 'fact', ?, 'Mira a perdu son porte-monnaie', 2)",
        (str(mira),),
    )
    conn.execute(
        "INSERT INTO interactions (timestamp_world, character_ids, summary) "
        "VALUES ('2087-03-16T11:00', ?, 'Mira a parlé avec Victor')",
        (str(mira),),
    )
    conn.commit()
    history = client.get(f"/api/characters/{mira}/history").json()
    kinds = [e["type"] for e in history]
    assert "event" in kinds and "interaction" in kinds and "move" in kinds
    times = [e["timestamp_world"] for e in history]
    assert times == sorted(times, reverse=True)
    move = next(e for e in history if e["type"] == "move")
    assert move["summary"].startswith("Bar Le Zinc")
    assert "apéro" in move["summary"]


def test_system_prompt_groups_traits_by_kind(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-16T08:00")
    conn.execute("INSERT INTO locations (name) VALUES ('Novamaire')")
    mira = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Mira', 1)"
    ).lastrowid
    for trait, kind in (
        ("blessée", "state"),
        ("croit que le bar est hanté", "belief"),
        ("retrouver son frère", "goal"),
    ):
        conn.execute(
            "INSERT INTO facts (character_id, text, kind, start_time) VALUES (?, ?, ?, ?)",
            (mira, trait, kind, "2087-03-16T08:00"),
        )
    conn.commit()
    character = conn.execute("SELECT * FROM characters").fetchone()
    prompt = build_system_prompt(conn, character, datetime.fromisoformat("2087-03-16T09:00"), "")
    assert "## État actuel\n- Depuis une heure : blessée" in prompt
    assert "## Ce que tu sais et crois\n- Depuis une heure : croit que le bar est hanté" in prompt
    assert "## Tes buts\n- Depuis une heure : retrouver son frère" in prompt


def test_mutator_trait_add_with_note_kind(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-16T08:00")
    conn.execute("INSERT INTO locations (name) VALUES ('Novamaire')")
    mira = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Mira', 1)"
    ).lastrowid
    conn.commit()
    characters = {"mira": mira}
    ok, summary = apply_mutation(
        conn,
        {"kind": "trait_add", "character": "Mira", "trait": "le bar est hanté", "note_kind": "belief"},
        characters,
        {},
        "2087-03-16T09:00",
        None,
        None,
        "local",
    )
    assert ok
    assert "croit désormais que" in summary
    row = conn.execute("SELECT * FROM facts").fetchone()
    assert row["kind"] == "belief"
    ok, summary = apply_mutation(
        conn,
        {"kind": "trait_add", "character": "Mira", "trait": "fatiguée"},
        characters,
        {},
        "2087-03-16T09:10",
        None,
        None,
        "local",
    )
    assert ok and "nouveau trait" in summary
    kinds = [r["kind"] for r in conn.execute("SELECT kind FROM facts WHERE kind IN ('state', 'belief', 'goal') ORDER BY id")]
    assert kinds == ["belief", "state"]


class ScriptedLLM:
    def __init__(self, reply):
        self.reply = reply

    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        yield self.reply


def test_librarian_extracts_notes(tmp_path):
    import asyncio
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-16T08:00")
    bar = conn.execute("INSERT INTO locations (name) VALUES ('Bar Le Zinc')").lastrowid
    mira = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Mira', ?)", (bar,)
    ).lastrowid
    session = conn.execute("INSERT INTO sessions (character_id) VALUES (?)", (mira,)).lastrowid
    conn.execute(
        "INSERT INTO session_characters (session_id, character_id, position) VALUES (?, ?, 0)",
        (session, mira),
    )
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content, character_id) "
        "VALUES (?, '2087-03-16T10:30', 'assistant', 'Le bar est hanté, je te le dis.', ?)",
        (session, mira),
    )
    conn.commit()
    reply = json.dumps(
        {
            "interactions": [],
            "events": [],
            "notes": [
                {"character": "Mira", "kind": "belief", "content": "le Bar Le Zinc est hanté"},
                {"character": "Inconnu", "kind": "goal", "content": "ignoré"},
            ],
        },
        ensure_ascii=False,
    )
    result = asyncio.run(extract(conn, ScriptedLLM(reply), session, "local"))
    assert result["notes"] == 1
    row = conn.execute("SELECT * FROM facts").fetchone()
    assert row["character_id"] == mira
    assert row["text"] == "le Bar Le Zinc est hanté"
    assert row["kind"] == "belief"


def test_apply_design_inserts_beliefs_and_goals(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-16T08:00")
    conn.execute("INSERT INTO locations (name) VALUES ('Novamaire')")
    conn.commit()
    proposal = {
        "name": "Jane",
        "description": "secrétaire",
        "personality": "rigoureuse",
        "intro": "Jane arrive en ville.",
        "beliefs": ["son chef la surveille"],
        "goals": ["décrocher une promotion"],
    }
    created, error = apply_design(conn, proposal, "2087-03-16T08:00", "local")
    assert error is None
    traits = conn.execute("SELECT text, kind FROM facts WHERE kind IN ('belief', 'goal') ORDER BY id").fetchall()
    assert [(t["text"], t["kind"]) for t in traits] == [
        ("son chef la surveille", "belief"),
        ("décrocher une promotion", "goal"),
    ]
