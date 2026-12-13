import json

from app.db import connect, init_world_state
from app.designer import apply_adaptation, apply_design, parse_design, parse_notes


def make_world(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-22T08:00")
    city = conn.execute("INSERT INTO locations (name) VALUES ('Quartier des Lilas')").lastrowid
    bar = conn.execute(
        "INSERT INTO locations (name, parent_id) VALUES ('Bar Le Zinc', ?)", (city,)
    ).lastrowid
    tower = conn.execute(
        "INSERT INTO locations (name, parent_id) VALUES ('Tour Meridian', ?)", (city,)
    ).lastrowid
    tom = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Tom', ?)", (bar,)
    ).lastrowid
    conn.commit()
    return conn, tom, bar, tower, city


def test_apply_design_full(tmp_path):
    conn, tom, bar, tower, city = make_world(tmp_path)
    proposal = {
        "name": "Jane",
        "description": "35 ans, tailleur gris, lunettes",
        "personality": "efficace au bureau, extravertie au bar",
        "intro": "Jane est devenue secrétaire à la Tour Meridian il y a deux ans.",
        "home": {"name": "Appartement de Jane", "parent": "Quartier des Lilas"},
        "schedules": [
            {
                "days": "1,2,3,4,5",
                "start_time": "09:00",
                "end_time": "17:00",
                "location": "Tour Meridian",
                "activity": "secrétariat",
            },
            {
                "days": "5",
                "start_time": "18:00",
                "end_time": "22:00",
                "location": "Bar Le Zinc",
                "activity": "apéro",
            },
        ],
        "relations": [{"character": "Tom", "status": "collegues", "note": "même tour"}],
        "occupations": ["secrétaire à la Tour Meridian", "habituée du Bar Le Zinc"],
    }
    created, error = apply_design(conn, proposal, "2087-03-22T08:00", "local")
    assert error is None
    assert created["name"] == "Jane"
    assert created["home"] == "Appartement de Jane"
    assert len(created["details"]) == 5
    assert created["rejected"] == []
    row = conn.execute("SELECT * FROM characters WHERE name = 'Jane'").fetchone()
    assert row["home_location_id"] == row["current_location_id"]
    home = conn.execute("SELECT * FROM locations WHERE name = 'Appartement de Jane'").fetchone()
    assert home["parent_id"] == city
    assert conn.execute("SELECT COUNT(*) FROM schedules WHERE character_id = ?", (row["id"],)).fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM location_history WHERE character_id = ?", (row["id"],)).fetchone()[0] == 1
    occupations = conn.execute(
        "SELECT trait FROM character_traits WHERE character_id = ? AND kind = 'state' ORDER BY id",
        (row["id"],),
    ).fetchall()
    assert [o["trait"] for o in occupations] == ["secrétaire à la Tour Meridian", "habituée du Bar Le Zinc"]
    intro = conn.execute(
        "SELECT * FROM events WHERE kind = 'fact' AND character_ids = ?",
        (str(row["id"]),),
    ).fetchone()
    assert intro["summary"].startswith("Jane")
    relation = conn.execute(
        "SELECT status FROM relations WHERE character_a = ? AND character_b = ?",
        sorted([tom, row["id"]]),
    ).fetchone()
    assert relation["status"] == "collegues"


def test_apply_design_rejections(tmp_path):
    conn, tom, bar, tower, city = make_world(tmp_path)
    proposal = {
        "name": "Jane",
        "schedules": [
            {"days": "9", "start_time": "09:00", "end_time": "17:00", "location": "Tour Meridian"}
        ],
        "relations": [{"character": "Inconnu", "status": "ami"}],
    }
    created, error = apply_design(conn, proposal, "2087-03-22T08:00", "local")
    assert error is None
    assert created["details"] == []
    assert len(created["rejected"]) == 2
    rejected = conn.execute("SELECT COUNT(*) FROM mutations WHERE applied = 0").fetchone()[0]
    assert rejected == 2
    assert conn.execute("SELECT COUNT(*) FROM schedules").fetchone()[0] == 0


def test_apply_design_existing_home_and_duplicate_name(tmp_path):
    conn, tom, bar, tower, city = make_world(tmp_path)
    proposal = {"name": "Tom", "home": {"name": "Bar Le Zinc"}}
    created, error = apply_design(conn, proposal, "2087-03-22T08:00", "local")
    assert created is None
    assert error == "personnage déjà existant"
    proposal = {"name": "Jane", "home": {"name": "Bar Le Zinc"}}
    created, error = apply_design(conn, proposal, "2087-03-22T08:00", "local")
    assert error is None
    row = conn.execute("SELECT * FROM characters WHERE name = 'Jane'").fetchone()
    assert row["home_location_id"] == bar
    assert conn.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 3


def test_parse_design_and_notes():
    assert parse_design('garbage {"name": "Jane"} trailing') == {"name": "Jane"}
    assert parse_design("pas de json") is None
    assert parse_notes('{"notes": "Tom travaille à la tour."}') == "Tom travaille à la tour."
    assert parse_notes("n'importe quoi") == ""


def test_generate_endpoint_two_llm_calls(tmp_path):
    from dataclasses import replace as dc_replace
    from pathlib import Path

    from app.config import Config
    from app.main import create_app
    from fastapi.testclient import TestClient

    class DesignerLLM:
        def __init__(self):
            self.calls = []

        async def stream_chat(self, messages, max_tokens=1024):
            self.calls.append(messages)
            if len(self.calls) == 1:
                yield json.dumps({"notes": "Tom travaille à la Tour Meridian et boit au Zinc."})
            else:
                yield json.dumps(
                    {
                        "name": "Jane",
                        "description": "secréétaire",
                        "personality": "surface sérieuse, fond festif",
                        "intro": "Jane est secrétaire à la Tour Meridian.",
                        "home": {"name": "Appartement de Jane", "parent": "Quartier des Lilas"},
                        "schedules": [
                            {
                                "days": "1,2,3,4,5",
                                "start_time": "09:00",
                                "end_time": "17:00",
                                "location": "Tour Meridian",
                                "activity": "secrétariat",
                            }
                        ],
                        "relations": [{"character": "Tom", "status": "collegues"}],
                    }
                )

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
    llm = DesignerLLM()
    client = TestClient(create_app(config, llm=llm))
    client.post("/api/locations", json={"name": "Quartier des Lilas"})
    client.post("/api/locations", json={"name": "Tour Meridian", "parent_id": 1})
    client.post("/api/characters", json={"name": "Tom"})

    response = client.post(
        "/api/characters/generate",
        json={"instruction": "Jane, secrétaire à la tour Meridian, se saoule quand elle peut au Bar Le Zinc."},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["name"] == "Jane"
    assert data["home"] == "Appartement de Jane"
    assert len(data["details"]) == 2
    assert len(llm.calls) == 2
    research_user = llm.calls[0][1]["content"]
    assert "Personnages existants : Tom" in research_user
    assert "Grands traits du personnage : Jane" in research_user
    design_user = llm.calls[1][1]["content"]
    assert "Notes sur le monde : Tom travaille à la Tour Meridian" in design_user

    row = client.get("/api/state").json()
    names = [c["name"] for c in row["characters"]]
    assert "Jane" in names

    bad_llm_client = TestClient(create_app(config, llm=BadLLM()))
    assert bad_llm_client.post("/api/characters/generate", json={"instruction": "x"}).status_code == 502


class BadLLM:
    async def stream_chat(self, messages, max_tokens=1024):
        yield "réponse sans json"


def test_apply_adaptation_replaces_schedules(tmp_path):
    conn, tom, bar, tower, city = make_world(tmp_path)
    conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, activity) "
        "VALUES (?, '1,2,3,4,5', '09:00', '17:00', 'ancien poste')",
        (tom,),
    )
    conn.commit()
    proposal = {
        "name": "Tom",
        "description": "Analyste, nouvelles lunettes",
        "personality": "plus posé",
        "intro": "Tom a changé de poste.",
        "home": {"name": "Appartement de Tom", "parent": "Quartier des Lilas"},
        "schedules": [
            {
                "days": "1,2,3,4,5",
                "start_time": "10:00",
                "end_time": "18:00",
                "location": "Tour Meridian",
                "activity": "nouveau poste",
            }
        ],
        "relations": [],
        "occupations": ["analyste à la Tour Meridian"],
    }
    result, error = apply_adaptation(conn, tom, proposal, "2087-03-22T09:00", "local")
    assert error is None
    assert result["rejected"] == []
    row = conn.execute("SELECT * FROM characters WHERE id = ?", (tom,)).fetchone()
    assert row["description"] == "Analyste, nouvelles lunettes"
    assert row["home_location_id"] is not None
    schedules = conn.execute("SELECT * FROM schedules WHERE character_id = ?", (tom,)).fetchall()
    assert len(schedules) == 1
    assert schedules[0]["activity"] == "nouveau poste"
    intro = conn.execute(
        "SELECT summary FROM events WHERE character_ids = ?", (str(tom),)
    ).fetchall()
    assert any("changé de poste" in row["summary"] for row in intro)
    occupation = conn.execute(
        "SELECT trait FROM character_traits WHERE character_id = ? AND kind = 'state'",
        (tom,),
    ).fetchone()
    assert occupation["trait"] == "analyste à la Tour Meridian"


class AdaptLLM:
    def __init__(self):
        self.calls = 0

    async def stream_chat(self, messages, max_tokens=1024):
        self.calls += 1
        if self.calls == 1:
            yield json.dumps({"notes": "Mira travaille désormais à la Tour Meridian"})
        else:
            yield json.dumps(
                {
                    "name": "Mira",
                    "description": "Serveuse devenue analyste",
                    "personality": "rigoureuse",
                    "intro": "Mira a changé de métier.",
                    "home": {"name": "Studio de Mira"},
                    "schedules": [
                        {
                            "days": "1,2,3,4,5",
                            "start_time": "09:00",
                            "end_time": "17:00",
                            "location": "Tour Meridian",
                            "activity": "analyse",
                        }
                    ],
                    "relations": [],
                }
            )


def test_adapt_endpoint_updates_character(tmp_path):
    from fastapi.testclient import TestClient

    from app.config import Config
    from app.main import create_app

    config = Config(
        llm_url="http://localhost:5001",
        llm_model="local",
        world_start_time="2087-03-22T08:00",
        minutes_per_message=2,
        recent_budget_tokens=4096,
        chars_per_token=4,
        server_host="127.0.0.1",
        server_port=8420,
        base_dir=tmp_path,
    )
    llm = AdaptLLM()
    client = TestClient(create_app(config, llm=llm))
    mira = client.post("/api/characters", json={"name": "Mira"}).json()["id"]
    tower = client.post("/api/locations", json={"name": "Tour Meridian"}).json()["id"]
    response = client.post(
        f"/api/characters/{mira}/adapt",
        json={"instruction": "Elle travaille maintenant à la Tour Meridian"},
    )
    assert response.status_code == 200
    assert llm.calls == 2
    state = client.get("/api/state").json()
    character = next(c for c in state["characters"] if c["id"] == mira)
    assert character["description"] == "Serveuse devenue analyste"
    schedules = client.get(f"/api/characters/{mira}/schedules").json()
    assert schedules["schedules"][0]["location_id"] == tower


def test_parse_design_repairs_truncated_json():
    truncated = (
        '```json\n{"name": "Jason", "description": "Un homme d\'une quarantaine d\'années",\n'
        '"schedules": [{"days": "1,2,3,4,5", "start_time": "08:00", "end_time": "12:00", '
        '"location": "Université", "activity": "Cours et'
    )
    proposal = parse_design(truncated)
    assert proposal is not None
    assert proposal["name"] == "Jason"
    assert proposal["schedules"][0]["location"] == "Université"


def test_parse_design_still_rejects_garbage():
    assert parse_design("pas du json du tout") is None


def test_apply_design_home_with_parenthetical_name(tmp_path):
    conn, tom, bar, tower, city = make_world(tmp_path)
    proposal = {
        "name": "Jason",
        "description": "Haut placé",
        "personality": "manipulateur",
        "home": {"name": "Appartement de Jason (Université)", "parent": "Quartier des Lilas"},
        "schedules": [],
        "relations": [],
    }
    created, error = apply_design(conn, proposal, "2087-03-22T08:00", "local")
    assert error is None
    assert created["home"] == "Appartement de Jason (Université)"


def test_apply_design_home_matches_existing_with_parenthetical_suffix(tmp_path):
    conn, tom, bar, tower, city = make_world(tmp_path)
    conn.execute("INSERT INTO locations (name, parent_id) VALUES ('Appartement de Jason', ?)", (city,))
    conn.commit()
    proposal = {
        "name": "Jason",
        "description": "Haut placé",
        "personality": "manipulateur",
        "home": {"name": "Appartement de Jason (Université)"},
        "schedules": [],
        "relations": [],
    }
    created, error = apply_design(conn, proposal, "2087-03-22T08:00", "local")
    assert error is None
    home = conn.execute(
        "SELECT COUNT(*) AS n FROM locations WHERE name LIKE 'Appartement de Jason%'"
    ).fetchone()
    assert home["n"] == 1
