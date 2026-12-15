import json
import time

from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app

KEV_RESPONSE = {
    "model": "kev-latest",
    "answers": {
        "importance": {"type": "noul", "noul": 0.5},
        "dialogue": {"type": "noul", "noul": 0.85},
        "scene": {"type": "noul", "noul": 0.4},
        "action": {"type": "noul", "noul": 0.3},
        "state": {"type": "noul", "noul": 0.1},
        "reveal": {"type": "noul", "noul": 0.75},
        "scene_repeat": {"type": "noul", "noul": 0.91},
        "state_repeat": {"type": "noul", "noul": 0.2},
    },
    "usage": {"input_tokens": 52, "output_tokens": 84},
    "latency_ms": 554.6,
}


class FakeLLM:
    def __init__(self):
        self.calls = []

    async def stream_chat(self, messages, max_tokens=1024):
        self.calls.append(messages)
        yield "Bonsoir"
        yield " !"


class FakeKev:
    def __init__(self):
        self.states = []

    async def analyze(self, state):
        self.states.append(state)
        return KEV_RESPONSE


def make_client(tmp_path, with_kev=True):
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
    client = TestClient(create_app(config, llm=llm))
    kev = None
    if with_kev:
        kev = FakeKev()
        client.app.state.kev = kev
    return client, llm, kev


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


def test_chat_stores_kev_analysis_after_reply(tmp_path):
    client, _, kev = make_client(tmp_path)
    session_id = make_session(client)
    events = send_chat(client, session_id)
    assistant_id = events[-1]["messages"][0]["id"]

    result = None
    for _ in range(100):
        response = client.get(f"/api/messages/{assistant_id}/kev")
        if response.status_code == 200:
            result = response.json()
            break
        time.sleep(0.02)

    assert result is not None
    assert result["message_id"] == assistant_id
    assert "Mira" in result["state"] or "Salut" in result["state"]
    assert result["normalized"]["importance"] == "light"
    assert result["normalized"]["components"]["dialogue"]["level"] == "strong"
    assert result["normalized"]["components"]["scene"]["repeat"] == 0.91
    assert len(kev.states) == 2


def test_post_reruns_analysis_and_get_returns_it(tmp_path):
    client, _, _ = make_client(tmp_path)
    session_id = make_session(client)
    events = send_chat(client, session_id)
    assistant_id = events[-1]["messages"][0]["id"]

    rerun = client.post(f"/api/messages/{assistant_id}/kev")
    assert rerun.status_code == 200
    assert rerun.json()["normalized"]["target_chars"] == 150

    stored = client.get(f"/api/messages/{assistant_id}/kev")
    assert stored.status_code == 200
    assert stored.json()["result"]["model"] == "kev-latest"

    assert client.post("/api/messages/9999/kev").status_code == 404
    assert client.get("/api/messages/9999/kev").status_code == 404


def test_user_message_gets_kev_result(tmp_path):
    client, _, kev = make_client(tmp_path)
    session_id = make_session(client)
    send_chat(client, session_id)
    rows = client.get(f"/api/sessions/{session_id}/messages").json()
    user_id = next(row["id"] for row in rows if row["role"] == "user")
    result = client.get(f"/api/messages/{user_id}/kev")
    assert result.status_code == 200
    assert "Salut" in result.json()["state"]
    assert "Salut" in kev.states[0]


def test_kev_state_scoped_to_analyzed_message(tmp_path):
    client, _, _ = make_client(tmp_path)
    session_id = make_session(client)
    send_chat(client, session_id, content="Premier message")
    send_chat(client, session_id, content="Deuxième message")
    rows = client.get(f"/api/sessions/{session_id}/messages").json()
    first_user = next(row for row in rows if row["content"] == "Premier message")
    last_message = rows[-1]

    first_state = client.get(f"/api/messages/{first_user['id']}/kev").json()["state"]
    last_state = client.get(f"/api/messages/{last_message['id']}/kev").json()["state"]

    assert "Premier message" in first_state
    assert "Deuxième message" not in first_state
    assert "Deuxième message" in last_state
    assert first_state != last_state


def test_chat_succeeds_when_kev_unreachable(tmp_path):
    client, _, _ = make_client(tmp_path, with_kev=False)
    session_id = make_session(client)
    events = send_chat(client, session_id)
    assert events[-1]["type"] == "done"
    assert events[-1]["messages"][0]["content"] == "Bonsoir !"
