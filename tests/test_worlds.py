import json
from pathlib import Path

from app.db import connect
from app.worlds import bootstrap, slugify, unique_path


def test_bootstrap_creates_first_world(tmp_path):
    registry = bootstrap(tmp_path, tmp_path / "data" / "worlds.json", tmp_path / "data" / "townengine.db")
    assert registry["current"] == "Premier monde"
    assert list(registry["worlds"]) == ["Premier monde"]
    assert (tmp_path / registry["worlds"]["Premier monde"]).parent.name == "worlds"


def test_bootstrap_registers_legacy_db(tmp_path):
    legacy = tmp_path / "data" / "townengine.db"
    connect(legacy)
    registry = bootstrap(tmp_path, tmp_path / "data" / "worlds.json", legacy)
    assert registry["worlds"]["townengine"] == "data/townengine.db"
    assert registry["current"] == "townengine"


def test_bootstrap_keeps_existing_registry(tmp_path):
    worlds_file = tmp_path / "data" / "worlds.json"
    worlds_file.parent.mkdir(parents=True)
    worlds_file.write_text(
        json.dumps({"current": "Zelda", "worlds": {"Zelda": "data/worlds/zelda.db"}}),
        encoding="utf-8",
    )
    registry = bootstrap(tmp_path, worlds_file, tmp_path / "data" / "townengine.db")
    assert registry["current"] == "Zelda"


def test_slugify_and_unique_path(tmp_path):
    assert slugify("Ma Petite Ville") == "ma-petite-ville"
    assert slugify("!!!") == "monde"
    first = unique_path(tmp_path, "Ville")
    first.touch()
    second = unique_path(tmp_path, "Ville")
    assert first.name == "ville.db"
    assert second.name == "ville-2.db"


def test_worlds_endpoints_flow(tmp_path):
    from app.config import Config
    from app.main import create_app
    from fastapi.testclient import TestClient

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
    client = TestClient(create_app(config, llm=SilentLLM()))

    listing = client.get("/api/worlds").json()
    assert listing["current"] == "Premier monde"
    assert len(listing["worlds"]) == 1

    client.post("/api/characters", json={"name": "Mira"})

    created = client.post("/api/worlds", json={"name": "Aventure"})
    assert created.status_code == 200
    assert created.json()["name"] == "Aventure"

    state = client.get("/api/state").json()
    assert state["world"] == "Aventure"
    assert state["characters"] == []
    assert client.get("/api/worlds").json()["current"] == "Aventure"

    reopened = client.post("/api/worlds/open", json={"name": "Premier monde"})
    assert reopened.status_code == 200
    state = client.get("/api/state").json()
    assert state["world"] == "Premier monde"
    assert any(c["name"] == "Mira" for c in state["characters"])

    assert client.post("/api/worlds", json={"name": "Aventure"}).status_code == 400
    assert client.post("/api/worlds/open", json={"name": "Inconnu"}).status_code == 404


def make_client(tmp_path, llm=None):
    from app.config import Config
    from app.main import create_app
    from fastapi.testclient import TestClient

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
    return TestClient(create_app(config, llm=llm or SilentLLM()))


def test_rules_are_per_world(tmp_path):
    client = make_client(tmp_path)

    assert client.get("/api/worlds/rules", params={"name": "Premier monde"}).json()["content"] == ""
    saved = client.post(
        "/api/worlds/rules",
        json={"name": "Premier monde", "content": "La magie est interdite en pleine journée."},
    )
    assert saved.status_code == 200
    assert (
        client.get("/api/worlds/rules", params={"name": "Premier monde"}).json()["content"].startswith("La magie")
    )

    client.post("/api/worlds", json={"name": "Aventure"})
    assert client.get("/api/worlds/rules", params={"name": "Aventure"}).json()["content"] == ""

    client.post(
        "/api/worlds/rules", json={"name": "Aventure", "content": "Ici tout le monde ment."}
    )
    assert client.get("/api/worlds/rules", params={"name": "Aventure"}).json()["content"] == "Ici tout le monde ment."
    assert (
        client.get("/api/worlds/rules", params={"name": "Premier monde"}).json()["content"].startswith("La magie")
    )
    assert client.get("/api/worlds/rules", params={"name": "Inconnu"}).status_code == 404


def test_duplicate_world_keeps_definition_drops_played(tmp_path):
    client = make_client(tmp_path)

    client.post("/api/worlds/rules", json={"name": "Premier monde", "content": "Règle de test."})
    city = client.post("/api/locations", json={"name": "Quartier"}).json()["id"]
    bar = client.post("/api/locations", json={"name": "Bar", "parent_id": city}).json()["id"]
    mira = client.post("/api/characters", json={"name": "Mira", "location_id": bar}).json()["id"]
    tom = client.post("/api/characters", json={"name": "Tom"}).json()["id"]
    client.post(
        f"/api/characters/{mira}/schedules",
        json={"days": "1,2", "start_time": "09:00", "end_time": "17:00", "location_id": bar, "activity": "travail"},
    )
    client.post("/api/characters", json={"name": "Fantôme"})
    session_id = client.post("/api/sessions", json={"character_ids": [mira]}).json()["id"]
    app_conn = client.app.state.conn
    app_conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, '2087-03-22T09:00', 'user', 'Joué')",
        (session_id,),
    )
    app_conn.execute(
        "INSERT INTO events (timestamp_world, kind, summary) VALUES ('2087-03-22T09:00', 'fact', 'Fait joué')"
    )
    app_conn.commit()

    response = client.post("/api/worlds/duplicate", json={"name": "Bifurcation"})
    assert response.status_code == 200

    client.post("/api/worlds/open", json={"name": "Bifurcation"})
    state = client.get("/api/state").json()
    assert state["world"] == "Bifurcation"
    names = sorted(c["name"] for c in state["characters"])
    assert names == ["Fantôme", "Mira", "Tom"]

    conn = client.app.state.conn
    assert conn.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM schedules").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM interactions").fetchone()[0] == 0
    mira_row = conn.execute("SELECT * FROM characters WHERE name = 'Mira'").fetchone()
    assert mira_row["current_location_id"] == bar
    history = conn.execute(
        "SELECT start_time FROM location_history WHERE character_id = ?", (mira_row["id"],)
    ).fetchall()
    assert len(history) == 1
    assert history[0]["start_time"] == "2087-03-22T08:00"
    assert (
        client.get("/api/worlds/rules", params={"name": "Bifurcation"}).json()["content"] == "Règle de test."
    )

    client.post("/api/worlds/open", json={"name": "Premier monde"})
    original = client.app.state.conn
    assert original.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1


class SilentLLM:
    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        yield "{}"
