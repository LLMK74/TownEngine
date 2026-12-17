from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"fakepngdata" * 10


class FakeLLM:
    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        yield "Bonsoir"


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


def seed_character(client):
    response = client.post("/api/characters", json={"name": "Mira"})
    assert response.status_code == 200
    return response.json()["id"]


def test_avatar_roundtrip(tmp_path):
    client = make_client(tmp_path)
    character_id = seed_character(client)

    response = client.get(f"/api/characters/{character_id}/avatar")
    assert response.status_code == 404

    state = client.get("/api/state").json()
    assert state["characters"][0]["has_avatar"] is False

    response = client.post(
        f"/api/characters/{character_id}/avatar",
        content=PNG_BYTES,
        headers={"Content-Type": "image/png"},
    )
    assert response.status_code == 200

    response = client.get(f"/api/characters/{character_id}/avatar")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")
    assert response.content == PNG_BYTES

    state = client.get("/api/state").json()
    assert state["characters"][0]["has_avatar"] is True


def test_avatar_rejects_bad_format(tmp_path):
    client = make_client(tmp_path)
    character_id = seed_character(client)
    response = client.post(
        f"/api/characters/{character_id}/avatar",
        content=b"not an image",
        headers={"Content-Type": "image/png"},
    )
    assert response.status_code == 400


def test_avatar_unknown_character(tmp_path):
    client = make_client(tmp_path)
    response = client.post("/api/characters/999/avatar", content=PNG_BYTES)
    assert response.status_code == 404


def test_avatar_delete(tmp_path):
    client = make_client(tmp_path)
    character_id = seed_character(client)
    client.post(f"/api/characters/{character_id}/avatar", content=PNG_BYTES)
    response = client.delete(f"/api/characters/{character_id}/avatar")
    assert response.status_code == 200
    assert client.get(f"/api/characters/{character_id}/avatar").status_code == 404
    state = client.get("/api/state").json()
    assert state["characters"][0]["has_avatar"] is False


def test_messages_include_char_id(tmp_path):
    client = make_client(tmp_path)
    character_id = seed_character(client)
    session_id = client.post("/api/sessions", json={"character_id": character_id}).json()["id"]

    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "role": "user", "content": "Salut"}
    ) as response:
        assert response.status_code == 200
        for _ in response.iter_lines():
            pass

    rows = client.get(f"/api/sessions/{session_id}/messages").json()
    assistant = [row for row in rows if row["role"] == "assistant"]
    assert assistant and assistant[0]["char_id"] == character_id
