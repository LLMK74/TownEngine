from fastapi.testclient import TestClient

from app.config import Config
from app.kobold import LLMError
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


def test_patch_character_updates_fields(tmp_path):
    client = make_client(tmp_path)
    character_id = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    response = client.patch(
        f"/api/characters/{character_id}",
        json={"name": "Mira Dupont", "description": "Serveuse", "home_location_id": bar},
    )
    assert response.status_code == 200
    state = client.get("/api/state").json()
    character = next(c for c in state["characters"] if c["id"] == character_id)
    assert character["name"] == "Mira Dupont"
    assert character["description"] == "Serveuse"
    assert character["home_location_id"] == bar


def test_patch_location_updates_fields(tmp_path):
    client = make_client(tmp_path)
    quartier = client.post("/api/locations", json={"name": "Quartier"}).json()["id"]
    bar = client.post("/api/locations", json={"name": "Bar", "parent_id": quartier}).json()["id"]
    response = client.patch(
        f"/api/locations/{bar}", json={"name": "Bar Le Zinc", "description": "Ambiance feutrée"}
    )
    assert response.status_code == 200
    locations = {l["id"]: l for l in client.get("/api/locations").json()}
    assert locations[bar]["name"] == "Bar Le Zinc"
    assert locations[bar]["description"] == "Ambiance feutrée"
    assert locations[bar]["parent_id"] == quartier


def test_patch_location_move_to_root(tmp_path):
    client = make_client(tmp_path)
    quartier = client.post("/api/locations", json={"name": "Quartier"}).json()["id"]
    bar = client.post("/api/locations", json={"name": "Bar", "parent_id": quartier}).json()["id"]
    response = client.patch(f"/api/locations/{bar}", json={"parent_id": None})
    assert response.status_code == 200
    locations = {l["id"]: l for l in client.get("/api/locations").json()}
    assert locations[bar]["parent_id"] is None


def test_patch_location_parent_unchanged_when_absent(tmp_path):
    client = make_client(tmp_path)
    quartier = client.post("/api/locations", json={"name": "Quartier"}).json()["id"]
    bar = client.post("/api/locations", json={"name": "Bar", "parent_id": quartier}).json()["id"]
    response = client.patch(f"/api/locations/{bar}", json={"description": "Feutré"})
    assert response.status_code == 200
    locations = {l["id"]: l for l in client.get("/api/locations").json()}
    assert locations[bar]["parent_id"] == quartier


def test_patch_location_parent_cycle_rejected(tmp_path):
    client = make_client(tmp_path)
    a = client.post("/api/locations", json={"name": "A"}).json()["id"]
    b = client.post("/api/locations", json={"name": "B", "parent_id": a}).json()["id"]
    response = client.patch(f"/api/locations/{a}", json={"parent_id": b})
    assert response.status_code == 400
    assert "boucle" in response.json()["detail"]


def test_patch_character_sets_persona_exclusively(tmp_path):
    client = make_client(tmp_path)
    jay = client.post("/api/characters", json={"name": "Jay", "is_user": True}).json()["id"]
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    response = client.patch(f"/api/characters/{mira}", json={"is_user": True})
    assert response.status_code == 200
    flags = {c["name"]: c["is_user"] for c in client.get("/api/state").json()["characters"]}
    assert flags["Mira"]
    assert not flags["Jay"]
    response = client.patch(f"/api/characters/{mira}", json={"is_user": False})
    assert response.status_code == 200
    flags = {c["name"]: c["is_user"] for c in client.get("/api/state").json()["characters"]}
    assert not flags["Mira"]
    assert not flags["Jay"]


def test_delete_clean_character_cascades_config(tmp_path):
    client = make_client(tmp_path)
    character_id = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    client.post(
        f"/api/characters/{character_id}/schedules",
        json={"days": "1", "start_time": "10:00", "end_time": "18:00", "activity": "travail"},
    )
    response = client.delete(f"/api/characters/{character_id}")
    assert response.status_code == 200
    state = client.get("/api/state").json()
    assert all(c["id"] != character_id for c in state["characters"])
    schedules = client.get(f"/api/characters/{character_id}/schedules")
    assert schedules.status_code == 200
    assert schedules.json() == {"schedules": [], "overrides": []}


def test_delete_character_with_messages_blocked(tmp_path):
    client = make_client(tmp_path)
    character_id = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    session_id = client.post("/api/sessions", json={"character_id": character_id}).json()["id"]
    with client.stream(
        "POST", "/api/chat", json={"session_id": session_id, "role": "user", "content": "Salut"}
    ) as response:
        "".join(response.iter_text())
    response = client.delete(f"/api/characters/{character_id}")
    assert response.status_code == 400
    assert "messages" in response.json()["detail"]


def test_delete_unused_location_ok(tmp_path):
    client = make_client(tmp_path)
    place = client.post("/api/locations", json={"name": "Coin perdu"}).json()["id"]
    response = client.delete(f"/api/locations/{place}")
    assert response.status_code == 200
    names = [l["name"] for l in client.get("/api/locations").json()]
    assert "Coin perdu" not in names


def test_delete_referenced_location_blocked(tmp_path):
    client = make_client(tmp_path)
    character_id = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    client.post(
        f"/api/characters/{character_id}/schedules",
        json={"days": "1", "start_time": "10:00", "end_time": "18:00", "location_id": bar, "activity": "travail"},
    )
    response = client.delete(f"/api/locations/{bar}")
    assert response.status_code == 400
    assert "emplois du temps" in response.json()["detail"]


def test_put_schedule_updates_rule(tmp_path):
    client = make_client(tmp_path)
    character_id = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    bar = client.post("/api/locations", json={"name": "Bar Le Zinc"}).json()["id"]
    rule_id = client.post(
        f"/api/characters/{character_id}/schedules",
        json={"days": "1,2,3,4,5", "start_time": "09:00", "end_time": "17:00", "activity": "travail"},
    ).json()["id"]
    response = client.put(
        f"/api/schedules/{rule_id}",
        json={"days": "5", "start_time": "18:00", "end_time": "22:00", "location_id": bar, "activity": "apéro"},
    )
    assert response.status_code == 200
    data = client.get(f"/api/characters/{character_id}/schedules").json()
    assert len(data["schedules"]) == 1
    rule = data["schedules"][0]
    assert rule["days"] == "5"
    assert rule["location_id"] == bar
    assert rule["activity"] == "apéro"


def test_put_unknown_schedule_rejected(tmp_path):
    client = make_client(tmp_path)
    response = client.put(
        "/api/schedules/999",
        json={"days": "1", "start_time": "09:00", "end_time": "17:00"},
    )
    assert response.status_code == 404


def test_character_relations_endpoint(tmp_path):
    client = make_client(tmp_path)
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    tom = client.post("/api/characters", json={"name": "Tom"}).json()["id"]
    conn = client.app.state.conn
    conn.execute(
        "INSERT INTO relations (character_a, character_b, status, note, start_time) VALUES (?, ?, ?, ?, ?)",
        (mira, tom, "collègues", "même tour", "2087-03-15T08:00"),
    )
    conn.commit()
    relations = client.get(f"/api/characters/{mira}/relations").json()
    assert len(relations) == 1
    assert relations[0]["name"] == "Tom"
    assert relations[0]["status"] == "collègues"
    assert relations[0]["character_id"] == tom
    unknown = client.get("/api/characters/999/relations")
    assert unknown.status_code == 404
