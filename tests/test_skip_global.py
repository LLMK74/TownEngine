import json
import sqlite3
from datetime import datetime as dt

from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app
from app.skip import (
    build_triage_messages,
    character_context,
    fallback_summary,
    find_copresence,
    pairwise_relations,
    parse_global_reply,
    parse_triage_reply,
)


GLOBAL_REPLY = json.dumps(
    {
        "resume": "Le quartier a vécu une soirée animée. Mira et Victor ont tenu le bar, Tom est passé les voir.",
        "interactions": [
            {
                "characters": ["Mira", "Victor"],
                "start": "2087-03-19T18:30",
                "end": "2087-03-19T22:00",
                "location": "Bar Le Zinc",
                "summary": "Mira a aidé Victor à fermer le bar en discutant du festival",
                "importance": 2,
            }
        ],
    },
    ensure_ascii=False,
)


class GlobalLLM:
    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        if "archiviste" in messages[0]["content"]:
            yield "{}"
        elif "narrateur d'un monde" in messages[0]["content"]:
            assert "Co-présences détectées" in messages[1]["content"]
            yield GLOBAL_REPLY
        else:
            yield "Ok."


def make_client(tmp_path, llm=None):
    config = Config(
        llm_url="http://localhost:5001",
        llm_model="local",
        world_start_time="2087-03-19T08:00",
        minutes_per_message=2,
        recent_budget_tokens=4096,
        chars_per_token=4,
        server_host="127.0.0.1",
        server_port=8420,
        base_dir=tmp_path,
    )
    return TestClient(create_app(config, llm=llm or GlobalLLM()))


def parse_sse(text):
    events = []
    for part in text.split("\n\n"):
        part = part.strip()
        if part.startswith("data:"):
            events.append(json.loads(part[5:]))
    return events


def test_find_copresence_merges_adjacent_segments():
    moves = {
        1: [[dt(2087, 3, 19, 18, 0), dt(2087, 3, 19, 18, 0), 5, None, "position"],
            [dt(2087, 3, 19, 18, 0), dt(2087, 3, 19, 23, 0), 2, "sert", "schedule"]],
        2: [[dt(2087, 3, 19, 16, 0), dt(2087, 3, 19, 23, 59), 2, "gère", "schedule"]],
    }
    meetings = find_copresence(moves)
    assert len(meetings) == 1
    assert meetings[0]["characters"] == (1, 2)
    assert meetings[0]["location_id"] == 2
    assert meetings[0]["start"] == dt(2087, 3, 19, 18, 0)
    assert meetings[0]["end"] == dt(2087, 3, 19, 23, 0)


def test_find_copresence_ignores_short_and_distant():
    moves = {
        1: [[dt(2087, 3, 19, 18, 0), dt(2087, 3, 19, 18, 10), 2, None, "schedule"]],
        2: [[dt(2087, 3, 19, 18, 0), dt(2087, 3, 19, 18, 10), 2, None, "schedule"],
            [dt(2087, 3, 19, 18, 10), dt(2087, 3, 19, 23, 0), 3, None, "schedule"]],
    }
    assert find_copresence(moves) == []


def test_parse_global_reply_tolerates_garbage():
    assert parse_global_reply("pas de json ici") == ("", [])
    resume, entries = parse_global_reply(GLOBAL_REPLY)
    assert resume.startswith("Le quartier a vécu")
    assert len(entries) == 1


def test_parse_triage_reply_filters_and_falls_back():
    meetings = [{"characters": (1, 2)}, {"characters": (3, 4)}, {"characters": (5, 6)}]
    assert parse_triage_reply('{"notable": [2, 0, 2, 9, "x"]}', meetings) == [
        meetings[2],
        meetings[0],
    ]
    assert parse_triage_reply("aucun json", meetings) == meetings
    assert parse_triage_reply('{"notable": []}', meetings) == []


def test_build_triage_messages_lists_indexed_meetings():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("CREATE TABLE locations (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY, character_id INTEGER, character_ids TEXT DEFAULT '', text TEXT, kind TEXT DEFAULT 'fact', start_time TEXT, end_time TEXT, superseded_by TEXT)")
    conn.execute("CREATE TABLE relations (id INTEGER PRIMARY KEY, character_a INTEGER, character_b INTEGER, status TEXT, start_time TEXT, end_time TEXT, note TEXT DEFAULT '')")
    conn.execute("INSERT INTO characters VALUES (1, 'Mira')")
    conn.execute("INSERT INTO characters VALUES (2, 'Victor')")
    conn.execute("INSERT INTO locations VALUES (3, 'Bar Le Zinc')")
    meetings = [
        {
            "characters": (1, 2),
            "location_id": 3,
            "start": dt(2087, 3, 19, 16, 0),
            "end": dt(2087, 3, 19, 18, 0),
        }
    ]
    messages = build_triage_messages(conn, meetings, dt(2087, 3, 19, 8, 0), dt(2087, 3, 19, 23, 0))
    assert "0. Mira et Victor à Bar Le Zinc de 16:00 à 18:00" in messages[1]["content"]


def test_character_context_includes_description_and_traits():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT, description TEXT)")
    conn.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY, character_id INTEGER, character_ids TEXT DEFAULT '', text TEXT, kind TEXT DEFAULT 'state', start_time TEXT, end_time TEXT, superseded_by TEXT)")
    conn.execute("INSERT INTO characters VALUES (1, 'Jason', 'Étudiant à l''université, fils de GoodVibes Inc.')")
    conn.execute("INSERT INTO characters VALUES (2, 'Jay', NULL)")
    conn.execute("INSERT INTO facts VALUES (1, 1, '', 'curieux', 'state', '2087-04-07T08:00', NULL, NULL)")

    lines = character_context(conn, {1, 2})
    assert lines[0] == "- Jason — Étudiant à l'université, fils de GoodVibes Inc. — état : curieux"
    assert lines[1] == "- Jay"


def test_pairwise_relations_lists_known_pairs_only():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("CREATE TABLE relations (id INTEGER PRIMARY KEY, character_a INTEGER, character_b INTEGER, status TEXT, start_time TEXT, end_time TEXT, note TEXT DEFAULT '')")
    conn.execute("INSERT INTO characters VALUES (1, 'Jason')")
    conn.execute("INSERT INTO characters VALUES (2, 'Jay')")
    conn.execute("INSERT INTO characters VALUES (3, 'Mira')")
    conn.execute("INSERT INTO relations VALUES (1, 1, 2, 'professeur de Jason', '2087-04-01T08:00', NULL, '')")
    conn.execute("INSERT INTO relations VALUES (2, 3, 1, 'connaissance', '2087-04-01T08:00', '2087-04-05T08:00', '')")

    assert pairwise_relations(conn, {1, 2}) == ["- Jason — Jay : professeur de Jason"]
    assert pairwise_relations(conn, {1, 3}) == []
    assert pairwise_relations(conn, {1}) == []


def test_parse_global_reply_repairs_truncated_json():
    cut = GLOBAL_REPLY.index("Mira a aidé Victor") + 12
    truncated = "```json\n" + GLOBAL_REPLY[:cut]
    resume, entries = parse_global_reply(truncated)
    assert resume.startswith("Le quartier a vécu")
    assert len(entries) == 1
    assert entries[0]["characters"] == ["Mira", "Victor"]


def test_global_skip_full_flow(tmp_path):
    client = make_client(tmp_path)
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    victor = client.post("/api/characters", json={"name": "Victor"}).json()["id"]
    for character_id, start in ((mira, "10:00"), (victor, "16:00")):
        client.post(
            f"/api/characters/{character_id}/schedules",
            json={"days": "1,2,3,4,5,6,7", "start_time": start, "end_time": "23:59", "location_id": bar},
        )
    session = client.post("/api/sessions", json={"character_id": mira}).json()["id"]

    with client.stream(
        "POST", "/api/skip/global", json={"minutes": 900, "session_id": session}
    ) as response:
        events = parse_sse("".join(response.iter_text()))

    types = [e["type"] for e in events]
    assert types[0] == "start" and types[-1] == "done"
    done = events[-1]
    assert done["world_time"] == "2087-03-19T23:00"
    assert done["interactions"] == 1
    assert "Saut global de 15 h 00" in done["message"]["content"]
    assert "Le quartier a vécu" in done["message"]["content"]

    interactions = client.get("/api/interactions").json()
    assert len(interactions) == 1
    assert interactions[0]["summary"].startswith("Mira a aidé Victor")
    assert interactions[0]["source_message_start"] is None
    assert interactions[0]["model"] == "local"

    journal_kinds = [e["kind"] for e in client.get("/api/events").json()]
    assert "skip_global" in journal_kinds

    messages = client.get(f"/api/sessions/{session}/messages").json()
    assert messages[-1]["role"] == "narrator"


def test_global_skip_without_session_and_llm_garbage(tmp_path):
    class GarbageLLM:
        async def stream_chat(self, messages, max_tokens=1024, **kwargs):
            yield "Je ne sais pas produire du JSON."

    client = make_client(tmp_path, llm=GarbageLLM())
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    client.post(
        f"/api/characters/{mira}/schedules",
        json={"days": "1,2,3,4,5,6,7", "start_time": "08:00", "end_time": "18:00", "location_id": bar},
    )
    with client.stream("POST", "/api/skip/global", json={"minutes": 60}) as response:
        events = parse_sse("".join(response.iter_text()))
    done = events[-1]
    assert done["type"] == "done"
    assert "Saut global de 1 h 00" in done["message"]["content"]
    assert "Mira : Bar Le Zinc (08:00–09:00)" in done["message"]["content"]
    assert client.post("/api/skip/global", json={"minutes": 60, "session_id": 999}).status_code == 404


def test_global_skip_triage_filters_meetings(tmp_path):
    class TriageNoneLLM:
        async def stream_chat(self, messages, max_tokens=1024, **kwargs):
            if "trieur" in messages[0]["content"]:
                yield '{"notable": []}'
            else:
                yield "Rien de notable pendant cette période."

    client = make_client(tmp_path, llm=TriageNoneLLM())
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    victor = client.post("/api/characters", json={"name": "Victor"}).json()["id"]
    for character_id, start in ((mira, "10:00"), (victor, "16:00")):
        client.post(
            f"/api/characters/{character_id}/schedules",
            json={"days": "1,2,3,4,5,6,7", "start_time": start, "end_time": "23:59", "location_id": bar},
        )

    with client.stream("POST", "/api/skip/global", json={"minutes": 900}) as response:
        events = parse_sse("".join(response.iter_text()))

    done = events[-1]
    assert done["type"] == "done"
    assert done["interactions"] == 0
    assert client.get("/api/interactions").json() == []


def test_fallback_summary_merges_same_location_segments():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("CREATE TABLE locations (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO characters VALUES (7, 'Mira')")
    conn.execute("INSERT INTO locations VALUES (3, 'Bar Le Zinc')")
    conn.execute("INSERT INTO locations VALUES (4, 'Bibliothèque')")

    moves = {
        7: [
            [dt(2087, 3, 19, 8, 0), dt(2087, 3, 19, 10, 0), 3, "sert", "schedule"],
            [dt(2087, 3, 19, 10, 0), dt(2087, 3, 19, 12, 0), 3, None, "schedule"],
            [dt(2087, 3, 19, 12, 0), dt(2087, 3, 19, 14, 0), 4, None, "schedule"],
        ]
    }
    summary = fallback_summary(conn, moves)
    assert summary == "Mira : Bar Le Zinc (08:00–12:00), Bibliothèque (12:00–14:00)"
