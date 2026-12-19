import json
from datetime import datetime

from app.character_view import build, render, world_state
from app.db import connect, init_world_state


def make_world(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-15T08:00")
    conn.execute("INSERT INTO locations (name, description) VALUES ('Novamaire', '')")
    bar = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES ('Bar Le Zinc', 1, 'Ambiance feutrée.')"
    ).lastrowid
    mira = conn.execute(
        "INSERT INTO characters (name, description, personality, current_location_id) VALUES (?, ?, ?, ?)",
        ("Mira", "Serveuse", "Ironique", bar),
    ).lastrowid
    jane = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Jane', ?)", (bar,)
    ).lastrowid
    conn.execute(
        "INSERT INTO relations (character_a, character_b, status, start_time) VALUES (?, ?, 'camarade', '2087-03-01T08:00')",
        (mira, jane),
    )
    conn.execute(
        "INSERT INTO facts (character_id, text, kind, start_time) VALUES (?, 'fatiguée', 'state', '2087-03-10T08:00')",
        (mira,),
    )
    conn.execute(
        "INSERT INTO facts (character_id, text, kind, start_time, end_time) VALUES (?, 'malade', 'state', '2087-03-01T08:00', '2087-03-05T08:00')",
        (mira,),
    )
    conn.commit()
    return conn, mira, jane, bar


def test_world_state_snapshot_lists_open_notes_and_relations(tmp_path):
    conn, mira, _jane, bar = make_world(tmp_path)
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    state = world_state(conn, character, datetime.fromisoformat("2087-03-15T20:30"))
    assert state["identity"]["name"] == "Mira"
    assert state["location"]["id"] == bar
    assert state["location"]["path"] == "Novamaire > Bar Le Zinc"
    assert state["location"]["description"] == "Ambiance feutrée."
    assert [(n["kind"], n["text"]) for n in state["notes"]] == [("state", "fatiguée")]
    assert state["notes"][0]["since"] == "quelques jours"
    assert state["relations"] == [
        {"name": "Jane", "status": "camarade", "since": "quelques semaines", "note": None}
    ]
    assert json.dumps(state)


def test_world_state_lists_occupants_with_durations(tmp_path):
    conn, mira, jane, bar = make_world(tmp_path)
    nyx = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Nyx', ?)", (bar,)
    ).lastrowid
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, ?, '2087-03-15T19:00')",
        (mira, bar),
    )
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, ?, '2087-03-15T20:00')",
        (jane, bar),
    )
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, ?, '2087-03-15T20:28')",
        (nyx, bar),
    )
    conn.commit()
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    state = world_state(conn, character, datetime.fromisoformat("2087-03-15T20:30"))
    assert state["location"]["since"] == "une heure"
    assert state["occupants"] == [
        {"name": "Jane", "since": "quelques minutes", "just_arrived": False},
        {"name": "Nyx", "since": "quelques minutes", "just_arrived": True},
    ]


def test_render_situation_shows_occupants_and_recent_arrival(tmp_path):
    conn, mira, jane, bar = make_world(tmp_path)
    nyx = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Nyx', ?)", (bar,)
    ).lastrowid
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, ?, '2087-03-15T20:00')",
        (jane, bar),
    )
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, ?, '2087-03-15T20:28')",
        (nyx, bar),
    )
    conn.commit()
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    text = build(conn, character, datetime.fromisoformat("2087-03-15T20:30"))
    assert "Personnes présentes ici : Jane (depuis quelques minutes), Nyx (vient d'arriver)\n" in text


def test_render_produces_markdown_sections(tmp_path):
    conn, mira, _jane, _bar = make_world(tmp_path)
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    text = build(conn, character, datetime.fromisoformat("2087-03-15T20:30"))
    assert "## État actuel\n- Depuis quelques jours : fatiguée\n" in text
    assert "## Relations\n- Jane : camarade, depuis quelques semaines\n" in text
    assert "## Situation\nDate et heure dans le monde : " in text
    assert "Lieu : Novamaire > Bar Le Zinc" in text
    assert "Ambiance feutrée." in text
    assert "malade" not in text


def test_render_shows_relation_note(tmp_path):
    conn, mira, jane, _bar = make_world(tmp_path)
    conn.execute(
        "UPDATE relations SET note = 'rapport tendu depuis l''incident du bar' WHERE character_a = ?",
        (mira,),
    )
    conn.commit()
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    text = build(conn, character, datetime.fromisoformat("2087-03-15T20:30"))
    assert "- Jane : camarade, depuis quelques semaines — rapport tendu depuis l'incident du bar" in text


def test_render_groups_notes_by_kind(tmp_path):
    conn, mira, _jane, _bar = make_world(tmp_path)
    conn.execute(
        "INSERT INTO facts (character_id, text, kind, start_time) VALUES (?, 'retrouver son médaille', 'goal', '2087-03-14T08:00')",
        (mira,),
    )
    conn.commit()
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    state = world_state(conn, character, datetime.fromisoformat("2087-03-15T20:30"))
    text = render(state)
    assert "## Tes buts\n- Depuis un jour : retrouver son médaille\n" in text
    assert "## État actuel" in text


def test_occupant_since_uses_schedule_not_stale_history(tmp_path):
    conn, mira, _jane, bar = make_world(tmp_path)
    richard = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Richard', ?)", (bar,)
    ).lastrowid
    conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, location_id, activity) "
        "VALUES (?, '1,2,3,4,5,6,7', '18:00', '23:00', ?, 'serve')",
        (richard, bar),
    )
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, ?, '2087-03-15T21:20')",
        (richard, bar),
    )
    conn.commit()
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    state = world_state(conn, character, datetime.fromisoformat("2087-03-15T21:28"))
    occupants = {o["name"]: o for o in state["occupants"]}
    assert occupants["Richard"]["since"] == "quelques heures"
    assert occupants["Richard"]["just_arrived"] is False


def test_occupant_absent_when_schedule_points_elsewhere(tmp_path):
    conn, mira, _jane, bar = make_world(tmp_path)
    office = conn.execute("INSERT INTO locations (name, parent_id) VALUES ('Bureau', 1)").lastrowid
    helen = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Helen', ?)", (bar,)
    ).lastrowid
    conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, location_id) "
        "VALUES (?, '1,2,3,4,5,6,7', '09:00', '23:00', ?)",
        (helen, office),
    )
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, ?, '2087-03-15T08:00')",
        (helen, bar),
    )
    conn.commit()
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    state = world_state(conn, character, datetime.fromisoformat("2087-03-15T21:28"))
    assert [o["name"] for o in state["occupants"]] == []
