import json

from fastapi.testclient import TestClient

from app.config import Config
from app.kobold import LLMError
from app.main import create_app


class FakeLLM:
    def __init__(self):
        self.calls = []

    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        self.calls.append(messages)
        for chunk in ["Bonsoir", " !"]:
            yield chunk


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
    llm = FakeLLM()
    return TestClient(create_app(config, llm=llm)), llm


def parse_sse(text):
    events = []
    for part in text.split("\n\n"):
        part = part.strip()
        if part.startswith("data:"):
            events.append(json.loads(part[5:]))
    return events


def seed_character(client):
    response = client.post(
        "/api/characters",
        json={"name": "Mira", "description": "Serveuse", "personality": "Ironique"},
    )
    assert response.status_code == 200
    return response.json()["id"]


def test_full_chat_flow(tmp_path):
    client, llm = make_client(tmp_path)
    character_id = seed_character(client)
    session_id = client.post("/api/sessions", json={"character_id": character_id}).json()["id"]

    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "role": "user", "content": "Salut !"}
    ) as response:
        events = parse_sse("".join(response.iter_text()))

    types = [event["type"] for event in events]
    assert types == ["start", "char_start", "delta", "delta", "done"]
    done = events[-1]
    assert len(done["messages"]) == 1
    assert done["messages"][0]["content"] == "Bonsoir !"
    assert done["messages"][0]["char_name"]
    assert done["world_time"] == "2087-03-15T08:02"
    assert done["messages"][0]["timestamp_world"] == "2087-03-15T08:00"

    assert llm.calls[0][0]["role"] == "system"
    assert llm.calls[0][-1] == {"role": "user", "content": "Salut !"}

    rows = client.get(f"/api/sessions/{session_id}/messages").json()
    assert [(row["role"], row["content"]) for row in rows] == [
        ("user", "Salut !"),
        ("assistant", "Bonsoir !"),
    ]

    state = client.get("/api/state").json()
    assert state["world_time"] == "2087-03-15T08:02"


def test_narrator_message_reaches_llm(tmp_path):
    client, llm = make_client(tmp_path)
    character_id = seed_character(client)
    session_id = client.post("/api/sessions", json={"character_id": character_id}).json()["id"]

    with client.stream(
        "POST",
        "/api/chat",
        json={"session_id": session_id, "role": "narrator", "content": "Il se met à pleuvoir."},
    ) as response:
        parse_sse("".join(response.iter_text()))

    assert llm.calls[0][-1] == {"role": "user", "content": "[Narration] Il se met à pleuvoir."}


def test_chat_rejects_unknown_session(tmp_path):
    client, _ = make_client(tmp_path)
    response = client.post("/api/chat", json={"session_id": 999, "role": "user", "content": "Salut"})
    assert response.status_code == 404


def test_chat_rejects_bad_role(tmp_path):
    client, _ = make_client(tmp_path)
    character_id = seed_character(client)
    session_id = client.post("/api/sessions", json={"character_id": character_id}).json()["id"]
    response = client.post("/api/chat", json={"session_id": session_id, "role": "assistant", "content": "x"})
    assert response.status_code == 400


def test_llm_error_is_surfaced(tmp_path):
    class BrokenLLM:
        async def stream_chat(self, messages, max_tokens=1024, **kwargs):
            raise LLMError("kobold injoignable")
            yield ""

    client, _ = make_client(tmp_path)
    client.app.state.llm = BrokenLLM()
    character_id = seed_character(client)
    session_id = client.post("/api/sessions", json={"character_id": character_id}).json()["id"]
    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "role": "user", "content": "Salut"}
    ) as response:
        events = parse_sse("".join(response.iter_text()))
    types = [event["type"] for event in events]
    assert "error" in types
    assert types[-1] == "done"
    assert events[-1]["messages"] == []
