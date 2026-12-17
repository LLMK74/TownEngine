import json
from datetime import datetime

from fastapi.testclient import TestClient

from app.config import Config
from app.db import connect, init_world_state
from app.librarian import LIBRARIAN_VERSION, extract
from app.memory import relevant_memories
from app.main import create_app


LIBRARIAN_JSON = json.dumps(
    {
        "interactions": [
            {
                "characters": ["Mira", "Jane"],
                "start": "2087-03-16T10:30",
                "end": "2087-03-16T11:00",
                "location": "Bar Le Zinc",
                "summary": "Mira et Jane ont parlé du festival du quartier",
                "importance": 3,
            }
        ],
        "events": [
            {"characters": ["Mira"], "start": "2087-03-16T10:00", "end": None, "summary": "Mira a perdu son médaillon", "importance": 2},
            {"characters": ["Zed l'inconnu"], "start": "2087-03-16T10:00", "end": None, "summary": "inventé", "importance": 2},
        ],
    },
    ensure_ascii=False,
)


class ScriptedLLM:
    def __init__(self, reply):
        self.reply = reply

    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        yield self.reply


def make_world(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-16T08:00")
    bar = conn.execute("INSERT INTO locations (name) VALUES ('Bar Le Zinc')").lastrowid
    mira = conn.execute("INSERT INTO characters (name, current_location_id) VALUES ('Mira', ?)", (bar,)).lastrowid
    jane = conn.execute("INSERT INTO characters (name, current_location_id) VALUES ('Jane', ?)", (bar,)).lastrowid
    session = conn.execute("INSERT INTO sessions (character_id) VALUES (?)", (mira,)).lastrowid
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, '2087-03-16T10:30', 'user', 'On ira au festival ?')",
        (session,),
    )
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, '2087-03-16T10:35', 'assistant', 'Bonne idée, je viens.')",
        (session,),
    )
    conn.commit()
    return conn, mira, jane, bar, session


def run(coro):
    import asyncio

    return asyncio.run(coro)


def test_extract_creates_memories_with_provenance(tmp_path):
    conn, mira, jane, bar, session = make_world(tmp_path)
    counts = run(extract(conn, ScriptedLLM(LIBRARIAN_JSON), session, "test-model"))
    assert counts == {"interactions": 1, "events": 1, "notes": 0, "closes": 0, "mutations": 0, "mutations_rejected": 0, "processed": 2}

    interaction = conn.execute("SELECT * FROM interactions").fetchone()
    assert interaction["character_ids"] == f"{min(mira, jane)},{max(mira, jane)}"
    assert interaction["location_id"] == bar
    assert interaction["importance"] == 3
    assert interaction["source_message_start"] == 1
    assert interaction["source_message_end"] == 2
    assert interaction["model"] == "test-model"
    assert interaction["prompt_version"] == LIBRARIAN_VERSION

    event = conn.execute("SELECT * FROM facts WHERE kind = 'fact'").fetchone()
    assert event["text"] == "Mira a perdu son médaillon"
    assert event["character_ids"] == str(mira)
    assert conn.execute("SELECT last_extracted_id FROM sessions WHERE id = ?", (session,)).fetchone()["last_extracted_id"] == 2


def test_extract_is_incremental(tmp_path):
    conn, mira, jane, bar, session = make_world(tmp_path)
    run(extract(conn, ScriptedLLM(LIBRARIAN_JSON), session, "test-model"))
    counts = run(extract(conn, ScriptedLLM(LIBRARIAN_JSON), session, "test-model"))
    assert counts["processed"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM interactions").fetchone()["n"] == 1


def test_extract_tolerates_garbage_output(tmp_path):
    conn, mira, jane, bar, session = make_world(tmp_path)
    counts = run(extract(conn, ScriptedLLM("Je ne peux pas répondre en JSON."), session, "m"))
    assert counts == {"interactions": 0, "events": 0, "notes": 0, "closes": 0, "mutations": 0, "mutations_rejected": 0, "processed": 2}
    assert conn.execute("SELECT last_extracted_id FROM sessions WHERE id = ?", (session,)).fetchone()["last_extracted_id"] == 2


def test_relevant_memories_scoring(tmp_path):
    conn, mira, jane, bar, session = make_world(tmp_path)
    conn.execute(
        "INSERT INTO interactions (timestamp_world, time_end, character_ids, location_id, summary, importance) "
        "VALUES ('2087-03-16T10:30', '2087-03-16T11:00', ?, ?, 'Mira et Jane ont parlé du festival du quartier', 3)",
        (f"{mira},{jane}", bar),
    )
    conn.execute(
        "INSERT INTO interactions (timestamp_world, time_end, character_ids, location_id, summary, importance) "
        "VALUES ('2086-01-01T10:30', '2086-01-01T11:00', ?, NULL, 'Mira et Jane ont parlé du mauvais temps', 1)",
        (f"{mira},{jane}",),
    )
    conn.commit()
    now = datetime.fromisoformat("2087-03-16T12:00")
    memories = relevant_memories(conn, mira, now, context_words={"festival"}, location_id=bar)
    assert memories[0]["summary"].startswith("Mira et Jane ont parlé du festival")
    assert memories[0]["kind"] == "interaction"
    assert len(memories) == 2
    memories_other = relevant_memories(conn, jane, now)
    assert {m["kind"] for m in memories_other} == {"interaction"}


def test_memories_injected_in_chat_prompt(tmp_path):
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
    client = TestClient(create_app(config, llm=ScriptedLLM(LIBRARIAN_JSON)))
    mira = client.post(
        "/api/characters", json={"name": "Mira", "personality": "Ironique"}
    ).json()["id"]
    client.post("/api/characters", json={"name": "Jane"}).json()
    session = client.post("/api/sessions", json={"character_id": mira}).json()["id"]
    client.post("/api/chat", json={"session_id": session, "role": "user", "content": "On va au festival demain ?"})
    extract_result = client.post(f"/api/sessions/{session}/extract").json()
    assert extract_result["interactions"] >= 1

    seen_prompts = []

    class CapturingLLM(ScriptedLLM):
        async def stream_chat(self, messages, max_tokens=1024, **kwargs):
            if "archiviste" not in messages[0]["content"]:
                seen_prompts.append(messages[0]["content"])
            yield "D'accord."

    client.app.state.llm = CapturingLLM("")
    client.post("/api/chat", json={"session_id": session, "role": "user", "content": "Tu te souviens du festival ?"})
    assert seen_prompts and "festival" in seen_prompts[-1]
