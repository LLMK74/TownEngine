import sqlite3

from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app


class FakeLLM:
    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        yield "Bonjour"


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


def world_db(tmp_path):
    (db_path,) = (tmp_path / "data" / "worlds").glob("*.db")
    return sqlite3.connect(db_path)


def test_move_character_updates_location_history_and_journal(tmp_path):
    client = make_client(tmp_path)
    character_id = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    studio = client.post("/api/locations", json={"name": "Studio de Mira"}).json()["id"]
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    client.patch(f"/api/characters/{character_id}", json={"home_location_id": studio})
    assert client.post(
        f"/api/characters/{character_id}/move", json={"location_id": studio}
    ).status_code == 200

    response = client.post(
        f"/api/characters/{character_id}/move",
        json={"location_id": bar, "reason": "Part se détendre après le travail"},
    )
    assert response.status_code == 200
    assert response.json()["ok"] is True

    state = client.get("/api/state").json()
    character = next(c for c in state["characters"] if c["id"] == character_id)
    assert character["current_location_id"] == bar
    assert character["location_name"] == "Bar Le Zinc"

    db = world_db(tmp_path)
    db.row_factory = sqlite3.Row
    history = db.execute(
        "SELECT location_id, end_time, note FROM location_history "
        "WHERE character_id = ? ORDER BY rowid",
        (character_id,),
    ).fetchall()
    assert len(history) == 2
    assert history[0]["location_id"] == studio
    assert history[0]["end_time"] is not None
    assert history[1]["location_id"] == bar
    assert history[1]["end_time"] is None
    assert history[1]["note"] == "Part se détendre après le travail"

    events = client.get("/api/events").json()
    assert any("Bar Le Zinc" in e["summary"] and "Mira" in e["summary"] for e in events)

    open_rows = db.execute(
        "SELECT COUNT(*) FROM location_history WHERE character_id = ? AND end_time IS NULL",
        (character_id,),
    ).fetchone()[0]
    assert open_rows == 1


def test_move_unknown_character_returns_404(tmp_path):
    client = make_client(tmp_path)
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    response = client.post("/api/characters/999/move", json={"location_id": bar})
    assert response.status_code == 404


def test_move_unknown_location_returns_400(tmp_path):
    client = make_client(tmp_path)
    character_id = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    response = client.post(
        f"/api/characters/{character_id}/move", json={"location_id": 999}
    )
    assert response.status_code == 404


def test_move_to_current_location_rejected(tmp_path):
    client = make_client(tmp_path)
    character_id = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    client.post(f"/api/characters/{character_id}/move", json={"location_id": bar})
    response = client.post(f"/api/characters/{character_id}/move", json={"location_id": bar})
    assert response.status_code == 400
