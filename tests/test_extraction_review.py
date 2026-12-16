import asyncio
import json

from fastapi.testclient import TestClient

from app.config import Config
from app.db import connect, init_world_state
from app.librarian import apply_proposals, propose

LIBRARIAN_JSON = json.dumps(
    {
        "interactions": [
            {
                "characters": ["Mira", "Jane"],
                "start": "2087-03-16T10:30",
                "end": "2087-03-16T11:00",
                "location": "Bar Le Zinc",
                "summary": "Mira et Jane ont parlé du festival",
                "importance": 3,
            }
        ],
        "events": [
            {
                "characters": ["Mira"],
                "start": "2087-03-16T10:45",
                "end": None,
                "summary": "Mira a perdu son médaillon",
                "importance": 2,
            }
        ],
        "notes": [{"character": "Mira", "kind": "goal", "content": "retrouver son médaillon"}],
        "mutations": [
            {"kind": "trait_add", "character": "Mira", "trait": "inquiète pour son médaillon", "note_kind": "state"}
        ],
    },
    ensure_ascii=False,
)


class ScriptedLLM:
    def __init__(self, reply):
        self.reply = reply

    async def stream_chat(self, messages, max_tokens=1024):
        yield self.reply


def make_world(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-16T08:00")
    bar = conn.execute("INSERT INTO locations (name) VALUES ('Bar Le Zinc')").lastrowid
    mira = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Mira', ?)", (bar,)
    ).lastrowid
    jane = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Jane', ?)", (bar,)
    ).lastrowid
    session = conn.execute("INSERT INTO sessions (character_id) VALUES (?)", (mira,)).lastrowid
    conn.execute(
        "INSERT INTO session_characters (session_id, character_id, position) VALUES (?, ?, 0)",
        (session, mira),
    )
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content, character_id) "
        "VALUES (?, '2087-03-16T10:30', 'user', 'On ira au festival ?', ?)",
        (session, mira),
    )
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content, character_id) "
        "VALUES (?, '2087-03-16T10:35', 'assistant', 'Bonne idée.', ?)",
        (session, jane),
    )
    conn.commit()
    return conn, mira, jane, bar, session


def run(coro):
    return asyncio.run(coro)


def test_propose_writes_nothing(tmp_path):
    conn, _, _, _, session = make_world(tmp_path)
    proposals = run(propose(conn, ScriptedLLM(LIBRARIAN_JSON), session, "test-model"))
    assert proposals["processed"] == 2
    assert proposals["last_message_id"] == 2
    assert len(proposals["interactions"]) == 1
    assert len(proposals["mutations"]) == 1
    assert conn.execute("SELECT COUNT(*) AS n FROM interactions").fetchone()["n"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM character_traits").fetchone()["n"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM mutations").fetchone()["n"] == 0
    assert (
        conn.execute("SELECT last_extracted_id FROM sessions WHERE id = ?", (session,)).fetchone()[
            "last_extracted_id"
        ]
        == 0
    )


def test_apply_proposals_inserts_and_advances_cursor(tmp_path):
    conn, _, _, _, session = make_world(tmp_path)
    proposals = run(propose(conn, ScriptedLLM(LIBRARIAN_JSON), session, "test-model"))
    proposals["model"] = "test-model"
    counts = apply_proposals(conn, proposals)
    assert counts["interactions"] == 1
    assert counts["events"] == 1
    assert counts["notes"] == 1
    assert counts["mutations"] == 1
    assert (
        conn.execute("SELECT last_extracted_id FROM sessions WHERE id = ?", (session,)).fetchone()[
            "last_extracted_id"
        ]
        == 2
    )
    note = conn.execute(
        "SELECT * FROM character_traits WHERE kind = 'goal'"
    ).fetchone()
    assert note["trait"] == "retrouver son médaillon"


def test_apply_proposals_honors_edits(tmp_path):
    conn, _, _, _, session = make_world(tmp_path)
    proposals = run(propose(conn, ScriptedLLM(LIBRARIAN_JSON), session, "test-model"))
    proposals["events"][0]["summary"] = "Mira a retrouvé son médaillon"
    proposals["events"] = proposals["events"][:1]
    proposals["interactions"] = []
    apply_proposals(conn, proposals)
    event = conn.execute("SELECT * FROM events WHERE kind = 'fact'").fetchone()
    assert event["summary"] == "Mira a retrouvé son médaillon"
    assert conn.execute("SELECT COUNT(*) AS n FROM interactions").fetchone()["n"] == 0


def test_apply_discarded_proposals_only_advances_cursor(tmp_path):
    conn, _, _, _, session = make_world(tmp_path)
    proposals = run(propose(conn, ScriptedLLM(LIBRARIAN_JSON), session, "test-model"))
    proposals["interactions"] = []
    proposals["events"] = []
    proposals["notes"] = []
    proposals["mutations"] = []
    counts = apply_proposals(conn, proposals)
    assert counts["interactions"] == 0
    assert (
        conn.execute("SELECT last_extracted_id FROM sessions WHERE id = ?", (session,)).fetchone()[
            "last_extracted_id"
        ]
        == 2
    )
    assert conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"] == 0


def make_api_client(tmp_path, replies):
    from app.main import create_app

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

    class Scripted:
        def __init__(self, replies):
            self.replies = list(replies)

        async def stream_chat(self, messages, max_tokens=1024):
            reply = self.replies.pop(0) if self.replies else "{}"
            yield reply

    llm = Scripted(replies)
    client = TestClient(create_app(config, llm=llm))
    return client, llm


def make_session(client):
    client.post("/api/characters", json={"name": "Mira", "description": "Serveuse", "personality": "Ironique"})
    client.post("/api/characters", json={"name": "Jane", "description": "Voisine", "personality": "Curieuse"})
    return client.post("/api/sessions", json={"character_id": 1}).json()["id"]


def send_chat(client, session_id, content="On ira au festival ?"):
    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "role": "user", "content": content}
    ) as response:
        return "".join(response.iter_text())


def test_extract_propose_apply_and_debug_endpoints(tmp_path):
    client, llm = make_api_client(tmp_path, [LIBRARIAN_JSON, LIBRARIAN_JSON])
    session_id = make_session(client)
    send_chat(client, session_id)

    proposals = client.post(f"/api/sessions/{session_id}/extract/propose").json()
    assert proposals["processed"] == 2
    assert len(proposals["interactions"]) == 1
    assert conn_count(client.app.state.conn, "interactions") == 0

    applied = client.post(
        f"/api/sessions/{session_id}/extract/apply", json=proposals
    ).json()
    assert applied["interactions"] == 1
    assert applied["notes"] == 1
    assert conn_count(client.app.state.conn, "interactions") == 1

    debug = client.get(f"/api/sessions/{session_id}/debug/prompt")
    assert debug.status_code == 200
    data = debug.json()
    assert data["prompts"][0]["character"] == "Mira"
    assert "Mira" in data["prompts"][0]["system_prompt"]


def conn_count(conn, table):
    return conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]


def parse_sse(text):
    events = []
    for part in text.split("\n\n"):
        part = part.strip()
        if part.startswith("data:"):
            events.append(json.loads(part[5:]))
    return events


def test_skip_local_returns_proposals_without_applying(tmp_path):
    client, llm = make_api_client(tmp_path, [LIBRARIAN_JSON, LIBRARIAN_JSON])
    session_id = make_session(client)
    send_chat(client, session_id)

    with client.stream(
        "POST", "/api/skip/local", json={"session_id": session_id, "minutes": 60}
    ) as response:
        events = parse_sse("".join(response.iter_text()))

    done = next(e for e in events if e["type"] == "done")
    assert len(done["proposals"]) == 1
    assert done["proposals"][0]["session_id"] == session_id
    assert len(done["proposals"][0]["interactions"]) == 1
    assert conn_count(client.app.state.conn, "mutations") == 0
    assert conn_count(client.app.state.conn, "interactions") == 0
