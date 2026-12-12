import json
from datetime import datetime as dt

from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app
from app.skip import find_copresence, parse_global_reply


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
    async def stream_chat(self, messages, max_tokens=1024):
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
        async def stream_chat(self, messages, max_tokens=1024):
            yield "Je ne sais pas produire du JSON."

    client = make_client(tmp_path, llm=GarbageLLM())
    client.post("/api/characters", json={"name": "Mira"})
    with client.stream("POST", "/api/skip/global", json={"minutes": 60}) as response:
        events = parse_sse("".join(response.iter_text()))
    done = events[-1]
    assert done["type"] == "done"
    assert "Saut global de 1 h 00" in done["message"]["content"]
    assert client.post("/api/skip/global", json={"minutes": 60, "session_id": 999}).status_code == 404
