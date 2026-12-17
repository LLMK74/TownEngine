import json

from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app


class FakeLLM:
    def __init__(self):
        self.calls = []

    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        self.calls.append(messages)
        yield "Bonsoir"
        yield " !"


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


def make_session(client):
    character_id = client.post(
        "/api/characters",
        json={"name": "Mira", "description": "Serveuse", "personality": "Ironique"},
    ).json()["id"]
    return client.post("/api/sessions", json={"character_id": character_id}).json()["id"]


def send_chat(client, session_id, content="Salut !"):
    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "role": "user", "content": content}
    ) as response:
        return parse_sse("".join(response.iter_text()))


def test_edit_and_delete_message(tmp_path):
    client, _ = make_client(tmp_path)
    session_id = make_session(client)
    events = send_chat(client, session_id)
    assistant_id = events[-1]["messages"][0]["id"]

    edited = client.put(f"/api/messages/{assistant_id}", json={"content": "Bonsoir, dit-elle."})
    assert edited.status_code == 200
    rows = client.get(f"/api/sessions/{session_id}/messages").json()
    assert rows[1]["content"] == "Bonsoir, dit-elle."

    assert client.put(f"/api/messages/{assistant_id}", json={"content": "   "}).status_code == 422
    assert client.put("/api/messages/9999", json={"content": "x"}).status_code == 404

    deleted = client.delete(f"/api/messages/{assistant_id}")
    assert deleted.status_code == 200
    rows = client.get(f"/api/sessions/{session_id}/messages").json()
    assert [row["role"] for row in rows] == ["user"]
    assert client.delete("/api/messages/9999").status_code == 404


def test_replay_regenerates_last_reply_without_advancing_time(tmp_path):
    client, llm = make_client(tmp_path)
    session_id = make_session(client)
    events = send_chat(client, session_id)
    assert events[-1]["world_time"] == "2087-03-15T08:02"
    calls_after_chat = len(llm.calls)

    with client.stream("POST", f"/api/sessions/{session_id}/replay") as response:
        events = parse_sse("".join(response.iter_text()))

    assert [event["type"] for event in events] == ["start", "char_start", "delta", "delta", "done"]
    assert events[-1]["world_time"] == "2087-03-15T08:02"
    assert len(llm.calls) == calls_after_chat + 1

    rows = client.get(f"/api/sessions/{session_id}/messages").json()
    assert [(row["role"], row["content"]) for row in rows] == [
        ("user", "Salut !"),
        ("assistant", "Bonsoir !"),
    ]


def test_replay_generates_reply_when_last_message_has_none(tmp_path):
    client, _ = make_client(tmp_path)
    session_id = make_session(client)

    with client.stream("POST", f"/api/sessions/{session_id}/replay") as response:
        events = parse_sse("".join(response.iter_text()))

    assert events[-1]["messages"]
    rows = client.get(f"/api/sessions/{session_id}/messages").json()
    assert [row["role"] for row in rows] == ["assistant"]


def test_replay_unknown_session(tmp_path):
    client, _ = make_client(tmp_path)
    response = client.post("/api/sessions/999/replay")
    assert response.status_code == 404


def test_chat_start_event_carries_user_message_id(tmp_path):
    client, _ = make_client(tmp_path)
    session_id = make_session(client)
    events = send_chat(client, session_id)
    rows = client.get(f"/api/sessions/{session_id}/messages").json()
    user_id = next(row["id"] for row in rows if row["role"] == "user")
    assert events[0]["type"] == "start"
    assert events[0]["message_id"] == user_id
