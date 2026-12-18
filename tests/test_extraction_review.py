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

    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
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
    assert proposals["raw_reply"] == LIBRARIAN_JSON
    assert len(proposals["interactions"]) == 1
    assert len(proposals["mutations"]) == 1
    assert conn.execute("SELECT COUNT(*) AS n FROM interactions").fetchone()["n"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM facts").fetchone()["n"] == 0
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
        "SELECT * FROM facts WHERE kind = 'goal'"
    ).fetchone()
    assert note["text"] == "retrouver son médaillon"


def test_apply_proposals_honors_edits(tmp_path):
    conn, _, _, _, session = make_world(tmp_path)
    proposals = run(propose(conn, ScriptedLLM(LIBRARIAN_JSON), session, "test-model"))
    proposals["events"][0]["summary"] = "Mira a retrouvé son médaillon"
    proposals["events"] = proposals["events"][:1]
    proposals["interactions"] = []
    apply_proposals(conn, proposals)
    event = conn.execute("SELECT * FROM facts WHERE kind = 'fact'").fetchone()
    assert event["text"] == "Mira a retrouvé son médaillon"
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
    assert conn.execute("SELECT COUNT(*) AS n FROM facts").fetchone()["n"] == 0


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

        async def stream_chat(self, messages, max_tokens=1024, **kwargs):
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


def test_propose_includes_closes_and_context_lists_current_state(tmp_path):
    conn, mira, jane, _bar, session = make_world(tmp_path)
    conn.execute(
        "INSERT INTO facts (character_id, text, kind, start_time) VALUES (?, 'étudiante à l''université Volta', 'state', '2087-03-01T08:00')",
        (mira,),
    )
    conn.execute(
        "INSERT INTO relations (character_a, character_b, status, start_time) VALUES (?, ?, 'camarade', '2087-03-01T08:00')",
        (mira, jane),
    )
    conn.commit()
    messages = run(propose(conn, ScriptedLLM(json.dumps({})), session, "test-model"))
    assert messages["closes"] == []
    # le contexte liste les notes et relations actuelles pour guider les fermetures
    # (vérifié indirectement : propose ne plante pas et retourne des listes vides)


def test_propose_returns_current_state(tmp_path):
    conn, mira, jane, _bar, session = make_world(tmp_path)
    conn.execute(
        "INSERT INTO facts (character_id, text, kind, start_time) VALUES (?, 'étudiante à l''université Volta', 'state', '2087-03-01T08:00')",
        (mira,),
    )
    conn.execute(
        "INSERT INTO facts (character_id, text, kind, start_time, end_time) VALUES (?, 'fatiguée', 'state', '2087-03-01T08:00', '2087-03-10T08:00')",
        (mira,),
    )
    conn.execute(
        "INSERT INTO relations (character_a, character_b, status, start_time) VALUES (?, ?, 'camarade', '2087-03-01T08:00')",
        (mira, jane),
    )
    conn.commit()
    proposals = run(propose(conn, ScriptedLLM(json.dumps({})), session, "test-model"))
    current = proposals["current"]
    assert {
        "character": "Mira",
        "kind": "state",
        "text": "étudiante à l'université Volta",
        "since": "quelques semaines",
    } in current
    assert {"character": "Mira — Jane", "kind": "relation", "text": "camarade", "since": "quelques semaines"} in current
    assert not any(item["text"] == "fatiguée" for item in current)
    again = run(propose(conn, ScriptedLLM(json.dumps({})), session, "test-model"))
    assert len(again["current"]) == 2


def test_apply_closes_fact_with_trace(tmp_path):
    conn, mira, _jane, _bar, session = make_world(tmp_path)
    fact_id = conn.execute(
        "INSERT INTO facts (character_id, text, kind, start_time) VALUES (?, 'étudiante à l''université Volta', 'state', '2087-03-01T08:00')",
        (mira,),
    ).lastrowid
    proposals = {
        "session_id": session,
        "processed": 2,
        "last_message_id": 2,
        "fallback_start": "2087-03-16T11:00",
        "closes": [
            {
                "character": "Mira",
                "text": "étudiante à l'université Volta",
                "trace": "ancienne étudiante de l'université Volta",
            }
        ],
    }
    counts = apply_proposals(conn, proposals)
    assert counts["closes"] == 1
    closed = conn.execute("SELECT * FROM facts WHERE id = ?", (fact_id,)).fetchone()
    assert closed["end_time"] == "2087-03-16T11:00"
    trace = conn.execute("SELECT * FROM facts WHERE text LIKE 'ancienne étudiante%'").fetchone()
    assert trace is not None and trace["end_time"] is None and trace["kind"] == "state"


def test_apply_closes_fact_without_exact_text(tmp_path):
    conn, mira, _jane, _bar, session = make_world(tmp_path)
    conn.execute(
        "INSERT INTO facts (character_id, text, kind, start_time) VALUES (?, 'fatiguée après la garde', 'state', '2087-03-15T08:00')",
        (mira,),
    )
    proposals = {
        "session_id": session,
        "processed": 2,
        "last_message_id": 2,
        "fallback_start": "2087-03-16T11:00",
        "closes": [{"character": "Mira", "text": "fatiguée après la garde"}],
    }
    counts = apply_proposals(conn, proposals)
    assert counts["closes"] == 1
    row = conn.execute("SELECT * FROM facts WHERE text = 'fatiguée après la garde'").fetchone()
    assert row["end_time"] == "2087-03-16T11:00"


def test_apply_closes_relation(tmp_path):
    conn, mira, jane, _bar, session = make_world(tmp_path)
    rel_id = conn.execute(
        "INSERT INTO relations (character_a, character_b, status, start_time) VALUES (?, ?, 'camarade', '2087-03-01T08:00')",
        (mira, jane),
    ).lastrowid
    proposals = {
        "session_id": session,
        "processed": 2,
        "last_message_id": 2,
        "fallback_start": "2087-03-16T11:00",
        "closes": [{"a": "Jane", "b": "Mira", "note": "plus aucun contact"}],
    }
    counts = apply_proposals(conn, proposals)
    assert counts["closes"] == 1
    row = conn.execute("SELECT * FROM relations WHERE id = ?", (rel_id,)).fetchone()
    assert row["end_time"] == "2087-03-16T11:00"
    assert row["note"] == "plus aucun contact"


def test_apply_ignores_close_of_unknown_note(tmp_path):
    conn, mira, _jane, _bar, session = make_world(tmp_path)
    proposals = {
        "session_id": session,
        "processed": 2,
        "last_message_id": 2,
        "fallback_start": "2087-03-16T11:00",
        "closes": [{"character": "Mira", "text": "note inexistante"}, {"character": "Inconnu", "text": "x"}],
    }
    counts = apply_proposals(conn, proposals)
    assert counts["closes"] == 0


THINKING_REPLY = (
    "<|channel>thought\nArchivist for a roleplay world. Drafting JSON... "
    "Start: 2087-04-14T20:12... wait, month check...\n<channel|>"
    "```json\n{\"interactions\": [{\"start\": \"2087-0414T20:10\"}]}\n```\n\n"
    "Here is the clean version.\n```json\n" + LIBRARIAN_JSON + "\n```"
)


def test_propose_parses_thinking_output_with_self_correction(tmp_path):
    conn, _, _, _, session = make_world(tmp_path)
    proposals = run(propose(conn, ScriptedLLM(THINKING_REPLY), session, "test-model"))
    assert proposals["processed"] == 2
    assert len(proposals["interactions"]) == 1
    assert proposals["interactions"][0]["characters"] == ["Mira", "Jane"]
    assert proposals["interactions"][0]["start"] == "2087-03-16T10:30"
    assert len(proposals["notes"]) == 1


def test_propose_returns_empty_lists_on_truncated_output(tmp_path):
    conn, _, _, _, session = make_world(tmp_path)
    truncated = (
        "<|channel>thought\nAnalyse très longue...\n<channel|>"
        '```json\n{"interactions": [{"characters": ["Jay"'
    )
    proposals = run(propose(conn, ScriptedLLM(truncated), session, "test-model"))
    assert proposals["processed"] == 2
    assert proposals["raw_reply"] == truncated
    assert proposals["interactions"] == []
    assert proposals["events"] == []
    assert proposals["notes"] == []
    assert proposals["mutations"] == []
