from datetime import datetime

import pytest

from app.dates_fr import format_elapsed
from app.db import connect, init_world_state
from app.prompt import build_system_prompt


@pytest.mark.parametrize(
    "start,now,expected",
    [
        ("2087-03-15T07:59:30", "2087-03-15T08:00:00", "une minute"),
        ("2087-03-15T07:50", "2087-03-15T08:00", "quelques minutes"),
        ("2087-03-15T07:00", "2087-03-15T08:00", "une heure"),
        ("2087-03-15T06:00", "2087-03-15T16:00", "quelques heures"),
        ("2087-03-13T20:00", "2087-03-15T08:00", "un jour"),
        ("2087-03-12T08:00", "2087-03-15T08:00", "quelques jours"),
        ("2087-03-08T08:00", "2087-03-15T08:00", "une semaine"),
        ("2087-02-20T08:00", "2087-03-15T08:00", "quelques semaines"),
        ("2087-02-01T08:00", "2087-03-15T08:00", "un mois"),
        ("2086-12-01T08:00", "2087-03-15T08:00", "quelques mois"),
        ("2086-03-15T08:00", "2087-03-15T08:00", "une année"),
        ("2084-03-15T08:00", "2087-03-15T08:00", "quelques années"),
    ],
)
def test_format_elapsed_bands(start, now, expected):
    assert format_elapsed(start, datetime.fromisoformat(now)) == expected


def test_format_elapsed_future_and_invalid():
    now = datetime.fromisoformat("2087-03-15T08:00")
    assert format_elapsed("2087-03-15T09:00", now) == "une minute"
    assert format_elapsed("pas-une-date", now) == ""
    assert format_elapsed(None, now) == ""


def make_world(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-15T08:00")
    conn.execute("INSERT INTO locations (name) VALUES ('Novamaire')")
    conn.execute("INSERT INTO locations (name, parent_id) VALUES ('Café', 1)")
    mira = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Mira', 2)"
    ).lastrowid
    tom = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Tom', 2)"
    ).lastrowid
    conn.commit()
    return conn, mira, tom


def test_prompt_annotates_relation_and_trait_durations(tmp_path):
    conn, mira, tom = make_world(tmp_path)
    conn.execute(
        "INSERT INTO relations (character_a, character_b, status, start_time) VALUES (?, ?, 'camarade', '2084-03-15T08:00')",
        (mira, tom),
    )
    conn.execute(
        "INSERT INTO character_traits (character_id, trait, kind, start_time) VALUES (?, 'fatiguée', 'state', '2087-03-13T08:00')",
        (mira,),
    )
    conn.execute(
        "INSERT INTO character_traits (character_id, trait, kind, start_time) VALUES (?, 'retrouver son frère', 'goal', '2087-03-01T08:00')",
        (mira,),
    )
    conn.commit()
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    prompt = build_system_prompt(conn, character, datetime.fromisoformat("2087-03-15T08:00"), "")
    assert "- Tom : camarade, depuis quelques années" in prompt
    assert "- Depuis quelques jours : fatiguée" in prompt
    assert "- Depuis quelques semaines : retrouver son frère" in prompt


def test_prompt_annotates_location_since(tmp_path):
    conn, mira, _tom = make_world(tmp_path)
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, 2, '2087-03-15T06:00')",
        (mira,),
    )
    conn.commit()
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    prompt = build_system_prompt(conn, character, datetime.fromisoformat("2087-03-15T08:00"), "")
    assert "Lieu : Novamaire > Café (depuis quelques heures)" in prompt


def test_prompt_structure_context_end_marker(tmp_path):
    conn, mira, _tom = make_world(tmp_path)
    conn.commit()
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    prompt = build_system_prompt(
        conn,
        character,
        datetime.fromisoformat("2087-03-15T08:00"),
        "",
        session_id=None,
        variation_notice="Pour cette réplique uniquement : commence par du dialogue.",
    )
    assert prompt.rstrip().endswith("Pour cette réplique uniquement : commence par du dialogue.")
    marker_index = prompt.rindex("# Fin du contexte de la scène")
    assert marker_index > prompt.index("## Situation")
    incarnation_index = prompt.index("## Comment incarner")
    character_index = prompt.index("## Personnage à incarner")
    assert character_index < incarnation_index
    assert incarnation_index < prompt.index("## Situation")
    assert "Prends en compte les informations jusqu'à « # Fin du contexte de la scène »" in prompt
    assert "La discussion qui suit peut influencer ou dévier du contexte" in prompt
    assert "Personnalité et traits sont des tendances de fond" not in prompt


def test_prompt_scene_relation_with_duration(tmp_path):
    conn, mira, tom = make_world(tmp_path)
    conn.execute(
        "INSERT INTO relations (character_a, character_b, status, start_time) VALUES (?, ?, 'professeur de Tom', '2085-03-15T08:00')",
        (mira, tom),
    )
    conn.commit()
    character = conn.execute("SELECT * FROM characters WHERE id = ?", (mira,)).fetchone()
    other = conn.execute("SELECT * FROM characters WHERE id = ?", (tom,)).fetchone()
    prompt = build_system_prompt(
        conn,
        character,
        datetime.fromisoformat("2087-03-15T08:00"),
        "",
        scene=[character, other],
    )
    assert "relation : professeur de Tom, depuis quelques années" in prompt
