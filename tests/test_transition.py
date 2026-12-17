import json

from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app


class FakeLLM:
    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        yield "{}"


def make_client(tmp_path):
    config = Config(
        llm_url="http://localhost:5001",
        llm_model="local",
        world_start_time="2087-03-15T08:00",
        minutes_per_message=2,
        recent_budget_tokens=4096,
        chars_per_token=4,
        server_host="127.0.0.1",
        server_port=8420,
        base_dir=tmp_path,
    )
    return TestClient(create_app(config, llm=FakeLLM()))


def test_transition_ends_session_moves_characters_and_opens_new(tmp_path):
    client = make_client(tmp_path)
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    biblio = client.post("/api/locations", json={"name": "Bibliothèque"}).json()["id"]
    mira = client.post("/api/characters", json={"name": "Mira", "location_id": bar}).json()["id"]
    tom = client.post("/api/characters", json={"name": "Tom", "location_id": bar}).json()["id"]
    session = client.post(
        "/api/sessions", json={"character_ids": [mira, tom], "location_id": bar}
    ).json()["id"]

    response = client.post(
        f"/api/sessions/{session}/transition",
        json={
            "location_id": biblio,
            "character_ids": [mira, tom],
            "note": "Ils quittent le bar pour étudier",
            "extract": False,
        },
    )
    assert response.status_code == 200
    data = response.json()
    new_session = data["id"]
    assert new_session != session
    assert len(data["moved"]) == 2

    state = client.get("/api/state").json()
    by_id = {c["id"]: c for c in state["characters"]}
    assert by_id[mira]["location_name"] == "Bibliothèque"
    assert by_id[tom]["location_name"] == "Bibliothèque"

    detail = client.get(f"/api/sessions/{new_session}").json()
    assert detail["location_id"] == biblio
    participants = client.get(f"/api/sessions/{new_session}/characters").json()
    assert {p["id"] for p in participants} == {mira, tom}

    events = client.get("/api/events").json()
    assert any("Bibliothèque" in e["summary"] for e in events)


def test_transition_skips_characters_already_at_destination(tmp_path):
    client = make_client(tmp_path)
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    biblio = client.post("/api/locations", json={"name": "Bibliothèque"}).json()["id"]
    mira = client.post("/api/characters", json={"name": "Mira", "location_id": biblio}).json()["id"]
    session = client.post("/api/sessions", json={"character_ids": [mira], "location_id": bar}).json()["id"]

    data = client.post(
        f"/api/sessions/{session}/transition",
        json={"location_id": biblio, "character_ids": [mira], "extract": False},
    ).json()
    assert data["moved"] == []


def test_transition_requires_characters_and_valid_ids(tmp_path):
    client = make_client(tmp_path)
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    session = client.post("/api/sessions", json={"character_ids": [mira]}).json()["id"]

    empty = client.post(
        f"/api/sessions/{session}/transition",
        json={"location_id": bar, "character_ids": [], "extract": False},
    )
    assert empty.status_code == 400

    unknown_character = client.post(
        f"/api/sessions/{session}/transition",
        json={"location_id": bar, "character_ids": [999], "extract": False},
    )
    assert unknown_character.status_code == 404

    unknown_location = client.post(
        f"/api/sessions/{session}/transition",
        json={"location_id": 999, "character_ids": [mira], "extract": False},
    )
    assert unknown_location.status_code == 404

    unknown_session = client.post(
        "/api/sessions/999/transition",
        json={"location_id": bar, "character_ids": [mira], "extract": False},
    )
    assert unknown_session.status_code == 404
