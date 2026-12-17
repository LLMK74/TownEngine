import json

from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app


class FakeLLM:
    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        if "archiviste" in messages[0]["content"]:
            yield '{}'
            return
        yield "Mira a travaillé au bureau."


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


def parse_sse(text):
    events = []
    for part in text.split("\n\n"):
        part = part.strip()
        if part.startswith("data:"):
            events.append(json.loads(part[5:]))
    return events


def seed_world(client):
    office = client.post("/api/locations", json={"name": "Bureau Acme"}).json()["id"]
    home = client.post("/api/locations", json={"name": "Chez Mira", "parent_id": office}).json()["id"]
    mira = client.post(
        "/api/characters",
        json={"name": "Mira", "location_id": home},
    ).json()["id"]
    return mira, office, home


def test_location_crud_and_tree(tmp_path):
    client = make_client(tmp_path)
    mira, office, home = seed_world(client)
    locations = client.get("/api/locations").json()
    assert {l["name"] for l in locations} == {"Bureau Acme", "Chez Mira"}
    assert locations[locations.index(next(l for l in locations if l["name"] == "Chez Mira"))]["parent_id"] == office
    client.patch(f"/api/locations/{home}", json={"description": "Petit studio"})
    assert any(l["description"] == "Petit studio" for l in client.get("/api/locations").json())
    assert client.post("/api/locations", json={"name": "x", "parent_id": 999}).status_code == 404


def test_schedule_crud_and_validation(tmp_path):
    client = make_client(tmp_path)
    mira, office, home = seed_world(client)
    response = client.post(
        f"/api/characters/{mira}/schedules",
        json={"days": "1,2,3,4,5", "start_time": "09:00", "end_time": "17:00", "location_id": office, "activity": "travaille"},
    )
    assert response.status_code == 200
    bad = client.post(
        f"/api/characters/{mira}/schedules",
        json={"days": "0,9", "start_time": "09:00", "end_time": "17:00"},
    )
    assert bad.status_code == 422
    data = client.get(f"/api/characters/{mira}/schedules").json()
    assert len(data["schedules"]) == 1
    schedule_id = data["schedules"][0]["id"]
    assert client.delete(f"/api/schedules/{schedule_id}").status_code == 200
    assert client.get(f"/api/characters/{mira}/schedules").json()["schedules"] == []


def test_time_advance_moves_character_per_schedule(tmp_path):
    client = make_client(tmp_path)
    mira, office, home = seed_world(client)
    client.post(
        f"/api/characters/{mira}/schedules",
        json={"days": "1,2,3,4,5,6,7", "start_time": "09:00", "end_time": "17:00", "location_id": office},
    )
    response = client.post("/api/time/advance", json={"minutes": 180})
    assert response.json()["world_time"] == "2087-03-16T11:00"
    state = client.get("/api/state").json()
    mira_state = next(c for c in state["characters"] if c["name"] == "Mira")
    assert mira_state["current_location_id"] == office


def test_skip_local_produces_event_narrator_message_and_clock(tmp_path):
    client = make_client(tmp_path)
    mira, office, home = seed_world(client)
    session_id = client.post("/api/sessions", json={"character_id": mira}).json()["id"]
    with client.stream(
        "POST", "/api/skip/local", json={"session_id": session_id, "minutes": 240}
    ) as response:
        events = parse_sse("".join(response.iter_text()))
    types = [e["type"] for e in events]
    assert types[0] == "start"
    assert types[-1] == "done"
    assert events[-1]["world_time"] == "2087-03-16T12:00"
    assert "Mira a travaillé au bureau." in events[-1]["message"]["content"]
    messages = client.get(f"/api/sessions/{session_id}/messages").json()
    assert messages[-1]["role"] == "narrator"
    assert "Saut de 4 h 00" in messages[-1]["content"]
    journal = client.get("/api/events").json()
    assert journal[0]["kind"] == "skip"
    assert journal[0]["character_ids"] == str(mira)
    assert journal[0]["time_end"] == "2087-03-16T12:00"


def test_skip_local_falls_back_when_llm_fails(tmp_path):
    class BrokenLLM:
        async def stream_chat(self, messages, max_tokens=1024, **kwargs):
            raise RuntimeError("injoignable")
            yield ""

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
    client = TestClient(create_app(config, llm=BrokenLLM()))
    mira, office, home = seed_world(client)
    session_id = client.post("/api/sessions", json={"character_id": mira}).json()["id"]
    with client.stream(
        "POST", "/api/skip/local", json={"session_id": session_id, "minutes": 60}
    ) as response:
        events = parse_sse("".join(response.iter_text()))
    assert events[-1]["type"] == "done"
    assert events[-1]["world_time"] == "2087-03-16T09:00"
    journal = client.get("/api/events").json()
    assert journal[0]["kind"] == "skip"
    assert journal[0]["summary"]


def test_skip_local_rejects_unknown_session(tmp_path):
    client = make_client(tmp_path)
    assert client.post("/api/skip/local", json={"session_id": 42, "minutes": 60}).status_code == 404
    assert client.post("/api/skip/local", json={"session_id": 1, "minutes": 0}).status_code == 422
