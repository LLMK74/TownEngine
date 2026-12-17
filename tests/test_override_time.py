from datetime import datetime

from fastapi.testclient import TestClient

from app.config import Config
from app.db import connect, init_world_state
from app.main import create_app
from app.mutator import apply_mutation
from app.schedule import resolve_at


class FakeLLM:
    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        yield "{}"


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


def make_conn(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-16T08:00")
    conn.execute("INSERT INTO locations (name) VALUES ('Novamaire')")
    conn.execute("INSERT INTO locations (name) VALUES ('Bar Le Zinc')")
    conn.execute("INSERT INTO locations (name) VALUES ('Bureau')")
    mira = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Mira', 1)"
    ).lastrowid
    conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, location_id, activity) "
        "VALUES (?, '1,2,3,4,5', '09:00', '17:00', 3, 'travail')",
        (mira,),
    )
    conn.commit()
    return conn, mira


def test_override_with_hours_applies_only_in_slot(tmp_path):
    conn, mira = make_conn(tmp_path)
    conn.execute(
        "INSERT INTO schedule_overrides (character_id, date_start, date_end, location_id, reason, start_time, end_time) "
        "VALUES (?, '2087-03-17', '2087-03-17', 2, 'entretien', '14:00', '15:00')",
        (mira,),
    )
    conn.commit()
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-17T14:30")) == (2, None, "override")
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-17T13:59")) == (3, "travail", "schedule")
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-17T15:00")) == (3, "travail", "schedule")
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-18T14:30")) == (3, "travail", "schedule")


def test_full_day_override_still_covers_whole_day(tmp_path):
    conn, mira = make_conn(tmp_path)
    conn.execute(
        "INSERT INTO schedule_overrides (character_id, date_start, date_end, location_id, reason) "
        "VALUES (?, '2087-03-16', '2087-03-17', 2, 'enlevée')",
        (mira,),
    )
    conn.commit()
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-16T08:00"))[2] == "override"
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-17T22:00"))[2] == "override"


def test_mutator_schedule_override_with_hours(tmp_path):
    conn, mira = make_conn(tmp_path)
    ok, summary = apply_mutation(
        conn,
        {
            "kind": "schedule_override",
            "character": "Mira",
            "date_start": "2087-03-16",
            "date_end": "2087-03-16",
            "location": "Bar Le Zinc",
            "activity": "entretien d'embauche",
            "reason": "entretien",
            "start_time": "14:00",
            "end_time": "15:00",
        },
        {"mira": mira},
        {"bar le zinc": 2},
        "2087-03-16T10:00",
        None,
        None,
        "local",
    )
    assert ok
    assert "14:00" in summary and "15:00" in summary
    row = conn.execute("SELECT * FROM schedule_overrides").fetchone()
    assert row["start_time"] == "14:00"
    assert row["end_time"] == "15:00"
    ok, info = apply_mutation(
        conn,
        {
            "kind": "schedule_override",
            "character": "Mira",
            "date_start": "2087-03-16",
            "date_end": "2087-03-16",
            "start_time": "25:00",
        },
        {"mira": mira},
        {},
        "2087-03-16T10:00",
        None,
        None,
        "local",
    )
    assert not ok and "HH:MM" in info
    ok, info = apply_mutation(
        conn,
        {
            "kind": "schedule_override",
            "character": "Mira",
            "date_start": "2087-03-16",
            "date_end": "2087-03-16",
            "start_time": "14:00",
        },
        {"mira": mira},
        {},
        "2087-03-16T10:00",
        None,
        None,
        "local",
    )
    assert not ok and "ensemble" in info


def test_override_api_create_edit_delete(tmp_path):
    client = make_client(tmp_path)
    home = client.post("/api/locations", json={"name": "Studio de Mira"}).json()["id"]
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    mira = client.post("/api/characters", json={"name": "Mira", "location_id": home}).json()["id"]
    created = client.post(
        f"/api/characters/{mira}/overrides",
        json={"date_start": "2087-03-16", "date_end": "2087-03-16", "location_id": bar,
              "reason": "entretien", "start_time": "14:00", "end_time": "15:00"},
    )
    assert created.status_code == 200
    override_id = created.json()["id"]
    schedules = client.get(f"/api/characters/{mira}/schedules").json()["overrides"]
    assert schedules[0]["start_time"] == "14:00"
    edited = client.put(
        f"/api/overrides/{override_id}",
        json={"date_start": "2087-03-16", "date_end": "2087-03-16", "location_id": bar,
              "reason": "entretien déplacé", "start_time": "16:00", "end_time": "17:00"},
    )
    assert edited.status_code == 200
    schedules = client.get(f"/api/characters/{mira}/schedules").json()["overrides"]
    assert schedules[0]["start_time"] == "16:00"
    assert schedules[0]["reason"] == "entretien déplacé"
    assert client.put(
        f"/api/overrides/{override_id}",
        json={"date_start": "2087-03-17", "date_end": "2087-03-16"},
    ).status_code == 422
    assert client.post(
        f"/api/characters/{mira}/overrides",
        json={"date_start": "2087-03-16", "date_end": "2087-03-16", "start_time": "14:00"},
    ).status_code == 422
    assert client.put(
        f"/api/overrides/{override_id}",
        json={"date_start": "2087-03-16", "date_end": "2087-03-16", "end_time": "15:00"},
    ).status_code == 422
    assert client.delete(f"/api/overrides/{override_id}").status_code == 200
    assert client.get(f"/api/characters/{mira}/schedules").json()["overrides"] == []
