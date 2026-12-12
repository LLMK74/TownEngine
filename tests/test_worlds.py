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


def test_rules_are_per_world(tmp_path):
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

    assert client.get("/api/rules").json()["content"] == ""
    saved = client.post("/api/rules", json={"content": "La magie est interdite en pleine journée."})
    assert saved.status_code == 200
    assert client.get("/api/rules").json()["content"].startswith("La magie")

    client.post("/api/worlds", json={"name": "Aventure"})
    assert client.get("/api/rules").json()["content"] == ""

    client.post("/api/worlds/open", json={"name": "Premier monde"})
    assert client.get("/api/rules").json()["content"].startswith("La magie")


class SilentLLM:
    async def stream_chat(self, messages, max_tokens=1024):
        yield "{}"
