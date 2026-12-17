import json

from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app


class MultiLLM:
    def __init__(self):
        self.calls = []

    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        self.calls.append(messages)
        system = messages[0]["content"]
        marker = "INCONNU"
        for name in ["Mira", "Tom", "Léna", "Victor", "Alex"]:
            if f"incarner : {name}" in system:
                marker = f"[{name}]"
                break
        yield marker


def make_client(tmp_path, llm=None):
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
    llm = llm if llm is not None else MultiLLM()
    return TestClient(create_app(config, llm=llm)), llm


def parse_sse(text):
    events = []
    for part in text.split("\n\n"):
        part = part.strip()
        if part.startswith("data:"):
            events.append(json.loads(part[5:]))
    return events


def test_persona_unique_and_flagged(tmp_path):
    client, _ = make_client(tmp_path)
    p1 = client.post(
        "/api/characters", json={"name": "Alex", "description": "Voyageur", "is_user": True}
    ).json()["id"]
    p2 = client.post(
        "/api/characters", json={"name": "Sam", "description": "Errant", "is_user": True}
    ).json()["id"]
    chars = client.get("/api/state").json()["characters"]
    flags = {c["id"]: c["is_user"] for c in chars}
    assert flags[p2] == 1
    assert flags[p1] == 0


def test_multi_character_session_chat(tmp_path):
    client, llm = make_client(tmp_path)
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    tom = client.post("/api/characters", json={"name": "Tom"}).json()["id"]
    alex = client.post(
        "/api/characters", json={"name": "Alex", "is_user": True}
    ).json()["id"]

    session_id = client.post(
        "/api/sessions", json={"character_ids": [alex, mira, tom]}
    ).json()["id"]

    participants = client.get(f"/api/sessions/{session_id}/characters").json()
    assert [p["name"] for p in participants] == ["Alex", "Mira", "Tom"]

    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "content": "Bonjour à tous"}
    ) as response:
        events = parse_sse("".join(response.iter_text()))

    types = [e["type"] for e in events]
    assert types.count("char_start") == 2
    assert types[-1] == "done"
    done = events[-1]
    assert [m["char_name"] for m in done["messages"]] == ["Mira", "Tom"]

    assert len(llm.calls) == 2
    assert "incarner : Mira" in llm.calls[0][0]["content"]
    assert "incarner : Tom" in llm.calls[1][0]["content"]
    assert "Alex" in llm.calls[0][0]["content"]
    assert "Mira" in llm.calls[1][0]["content"]

    rows = client.get(f"/api/sessions/{session_id}/messages").json()
    assert [(r["role"], r["char_name"]) for r in rows] == [
        ("user", "Alex"),
        ("assistant", "Mira"),
        ("assistant", "Tom"),
    ]

    assert done["world_time"] == "2087-03-15T08:02"


def test_transcript_prefixed_in_multi_npc_session(tmp_path):
    client, llm = make_client(tmp_path)
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    tom = client.post("/api/characters", json={"name": "Tom"}).json()["id"]
    session_id = client.post(
        "/api/sessions", json={"character_ids": [mira, tom]}
    ).json()["id"]

    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "content": "Salut"}
    ) as response:
        parse_sse("".join(response.iter_text()))

    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "content": "Et encore ?"}
    ) as response:
        parse_sse("".join(response.iter_text()))

    second_call = llm.calls[3]
    contents = [m["content"] for m in second_call]
    assert any(c == "Mira : [Mira]" for c in contents)
    assert any(c == "Tom : [Tom]" for c in contents)
    assert any(c == "Alex : Salut" or c == "Salut" for c in contents) or any(
        c.startswith("Et encore") for c in contents
    )


def test_single_npc_session_not_prefixed(tmp_path):
    client, llm = make_client(tmp_path)
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    session_id = client.post("/api/sessions", json={"character_id": mira}).json()["id"]

    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "content": "Salut"}
    ) as response:
        parse_sse("".join(response.iter_text()))

    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "content": "Re"}
    ) as response:
        parse_sse("".join(response.iter_text()))

    second_call = llm.calls[1]
    contents = [m["content"] for m in second_call]
    assert "[Mira]" in contents


def test_add_participant_after_creation(tmp_path):
    client, _ = make_client(tmp_path)
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    tom = client.post("/api/characters", json={"name": "Tom"}).json()["id"]
    session_id = client.post("/api/sessions", json={"character_id": mira}).json()["id"]

    response = client.post(
        f"/api/sessions/{session_id}/characters", json={"character_id": tom}
    )
    assert response.status_code == 200
    names = [p["name"] for p in client.get(f"/api/sessions/{session_id}/characters").json()]
    assert names == ["Mira", "Tom"]

    assert (
        client.post(
            f"/api/sessions/{session_id}/characters", json={"character_id": tom}
        ).status_code
        == 200
    )
    names = [p["name"] for p in client.get(f"/api/sessions/{session_id}/characters").json()]
    assert names == ["Mira", "Tom"]


def test_narrator_advance_minutes(tmp_path):
    client, _ = make_client(tmp_path)
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    session_id = client.post("/api/sessions", json={"character_id": mira}).json()["id"]

    with client.stream(
        "POST",
        "/api/chat",
        json={
            "session_id": session_id,
            "role": "narrator",
            "content": "Une heure passe.",
            "advance_minutes": 60,
        },
    ) as response:
        events = parse_sse("".join(response.iter_text()))

    assert events[-1]["world_time"] == "2087-03-15T09:00"


def test_session_without_npc_rejected(tmp_path):
    client, _ = make_client(tmp_path)
    alex = client.post("/api/characters", json={"name": "Alex", "is_user": True}).json()["id"]
    session_id = client.post("/api/sessions", json={"character_id": alex}).json()["id"]
    response = client.post("/api/chat", json={"session_id": session_id, "content": "Salut"})
    assert response.status_code == 400


def test_old_session_without_participants_table_rows(tmp_path):
    client, llm = make_client(tmp_path)
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    session_id = client.post("/api/sessions", json={"character_id": mira}).json()["id"]
    conn = client.app.state.conn
    conn.execute("DELETE FROM session_characters WHERE session_id = ?", (session_id,))
    conn.commit()

    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "content": "Salut"}
    ) as response:
        events = parse_sse("".join(response.iter_text()))

    assert [m["char_name"] for m in events[-1]["messages"]] == ["Mira"]


def test_speaker_prefix_stripped_from_reply(tmp_path):
    class PrefixedLLM:
        def __init__(self):
            self.calls = []

        async def stream_chat(self, messages, max_tokens=1024, **kwargs):
            self.calls.append(messages)
            yield "Lena : Bonjour Tom, bienvenue à la bibliothèque."

    client, _ = make_client(tmp_path, llm=PrefixedLLM())
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    tom = client.post("/api/characters", json={"name": "Tom"}).json()["id"]
    lena = client.post("/api/characters", json={"name": "Lena"}).json()["id"]
    session_id = client.post(
        "/api/sessions", json={"character_ids": [tom, lena]}
    ).json()["id"]

    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "content": "Bonjour"}
    ) as response:
        events = parse_sse("".join(response.iter_text()))

    saved = events[-1]["messages"]
    assert saved[0]["char_name"] == "Tom"
    assert saved[0]["content"] == "Bonjour Tom, bienvenue à la bibliothèque."

    rows = client.get(f"/api/sessions/{session_id}/messages").json()
    assert rows[1]["content"] == "Bonjour Tom, bienvenue à la bibliothèque."


def test_multi_call_has_speaker_reminder(tmp_path):
    client, llm = make_client(tmp_path)
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    tom = client.post("/api/characters", json={"name": "Tom"}).json()["id"]
    session_id = client.post(
        "/api/sessions", json={"character_ids": [mira, tom]}
    ).json()["id"]

    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "content": "Salut"}
    ) as response:
        parse_sse("".join(response.iter_text()))

    assert len(llm.calls) == 2
    assert "tu incarnes Mira" in llm.calls[0][-1]["content"]
    assert "tu incarnes Tom" in llm.calls[1][-1]["content"]


def test_persona_can_join_and_leave_scene(tmp_path):
    client, _ = make_client(tmp_path)
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    alex = client.post(
        "/api/characters", json={"name": "Alex", "is_user": True}
    ).json()["id"]

    session_id = client.post("/api/sessions", json={"character_id": mira}).json()["id"]
    names = [p["name"] for p in client.get(f"/api/sessions/{session_id}/characters").json()]
    assert names == ["Mira"]

    assert (
        client.post(
            f"/api/sessions/{session_id}/characters", json={"character_id": alex}
        ).status_code
        == 200
    )
    names = [p["name"] for p in client.get(f"/api/sessions/{session_id}/characters").json()]
    assert names == ["Mira", "Alex"]

    response = client.delete(f"/api/sessions/{session_id}/characters/{alex}")
    assert response.status_code == 200
    names = [p["name"] for p in client.get(f"/api/sessions/{session_id}/characters").json()]
    assert names == ["Mira"]

    assert (
        client.delete(f"/api/sessions/{session_id}/characters/{alex}").status_code == 200
    )


def test_session_with_location(tmp_path):
    client, llm = make_client(tmp_path)
    bar_id = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    tom = client.post("/api/characters", json={"name": "Tom"}).json()["id"]
    session_id = client.post(
        "/api/sessions",
        json={"character_ids": [mira, tom], "location_id": bar_id},
    ).json()["id"]

    session = client.get(f"/api/sessions/{session_id}").json()
    assert session["location_id"] == bar_id
    assert session["location_name"] == "Bar Le Zinc"

    assert (
        client.post(
            "/api/sessions", json={"character_id": mira, "location_id": 999}
        ).status_code
        == 404
    )

    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "content": "Salut"}
    ) as response:
        parse_sse("".join(response.iter_text()))

    assert "Lieu de la scène" in llm.calls[0][0]["content"]
    assert "Bar Le Zinc" in llm.calls[0][0]["content"]
