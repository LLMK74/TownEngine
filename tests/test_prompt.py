from datetime import datetime

from app.db import connect, init_world_state
from app.prompt import (
    build_llm_messages,
    build_system_prompt,
    estimate_tokens,
    location_path,
)


def make_world(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-15T08:00")
    conn.execute("INSERT INTO locations (name, description) VALUES ('Novamaire', '')")
    quartier = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES ('Quartier des Lilas', 1, 'Quartier calme.')"
    ).lastrowid
    conn.execute(
        "INSERT INTO characters (name, description, personality, current_location_id) VALUES (?, ?, ?, ?)",
        ("Mira", "Serveuse", "Ironique", quartier),
    )
    conn.commit()
    return conn


def test_location_path_walks_parents(tmp_path):
    conn = make_world(tmp_path)
    assert location_path(conn, 2) == "Novamaire > Quartier des Lilas"
    assert location_path(conn, None) == "Inconnu"


def test_system_prompt_contains_character_and_rules(tmp_path):
    conn = make_world(tmp_path)
    character = conn.execute("SELECT * FROM characters").fetchone()
    prompt = build_system_prompt(
        conn, character, datetime.fromisoformat("2087-03-15T20:30"), "La magie n'existe pas."
    )
    assert "Mira" in prompt
    assert "Ironique" in prompt
    assert "Novamaire > Quartier des Lilas" in prompt
    assert "La magie n'existe pas." in prompt
    assert "samedi 15 mars 2087, 20:30" in prompt


def test_system_prompt_scene_shows_roles_and_relations(tmp_path):
    conn = make_world(tmp_path)
    jay = conn.execute(
        "INSERT INTO characters (name, description, personality, current_location_id) VALUES (?, ?, ?, 2)",
        ("Jay", "Professeur à l'université, la quarantaine", "Sévère mais juste"),
    ).lastrowid
    mira = conn.execute("SELECT * FROM characters").fetchone()
    jay_row = conn.execute("SELECT * FROM characters WHERE id = ?", (jay,)).fetchone()
    conn.execute(
        "INSERT INTO relations (character_a, character_b, status, start_time) VALUES (?, ?, ?, '2087-03-15T08:00')",
        (jay, mira["id"], "professeur de Mira"),
    )
    conn.commit()

    prompt = build_system_prompt(
        conn,
        mira,
        datetime.fromisoformat("2087-03-15T20:30"),
        "",
        scene=[mira, jay_row],
    )
    assert "Professeur à l'université" in prompt
    assert "caractère : Sévère mais juste" in prompt
    assert "relation : professeur de Mira" in prompt


def test_system_prompt_reply_style_and_limit(tmp_path):
    conn = make_world(tmp_path)
    character = conn.execute("SELECT * FROM characters").fetchone()
    prompt = build_system_prompt(
        conn,
        character,
        datetime.fromisoformat("2087-03-15T20:30"),
        "",
        max_reply_chars=250,
    )
    assert "au plus 250 caractères" in prompt
    assert "Mêle dialogue, émotions et action" in prompt


def test_build_llm_messages_respects_budget(tmp_path):
    conn = make_world(tmp_path)
    session = conn.execute("INSERT INTO sessions (character_id) VALUES (1)").lastrowid
    for i in range(50):
        conn.execute(
            "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, ?, ?, ?)",
            (session, "2087-03-15T08:00", "user", "x" * 2000),
        )
    conn.commit()
    messages = build_llm_messages(conn, session, "sys", recent_budget_tokens=1100, chars_per_token=4)
    assert len(messages) == 3
    assert messages[0] == {"role": "system", "content": "sys"}
    assert messages[-1]["role"] == "user"
    assert messages[-1]["content"] == "x" * 2000


def test_narrator_messages_are_prefixed(tmp_path):
    conn = make_world(tmp_path)
    session = conn.execute("INSERT INTO sessions (character_id) VALUES (1)").lastrowid
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, ?, 'narrator', 'Il pleut.')",
        (session, "2087-03-15T08:00"),
    )
    conn.commit()
    messages = build_llm_messages(conn, session, "sys", recent_budget_tokens=1000, chars_per_token=4)
    assert messages[1]["role"] == "user"
    assert messages[1]["content"].startswith("[Narration]")


def test_estimate_tokens_counts_chars():
    assert estimate_tokens("a" * 400, 4) == 101


def test_build_llm_messages_clamped_by_max_context(tmp_path):
    conn = make_world(tmp_path)
    session = conn.execute("INSERT INTO sessions (character_id) VALUES (1)").lastrowid
    for i in range(50):
        conn.execute(
            "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, ?, ?, ?)",
            (session, "2087-03-15T08:00", "user", "x" * 2000),
        )
    conn.commit()
    system_prompt = "s" * 4000
    messages = build_llm_messages(
        conn,
        session,
        system_prompt,
        recent_budget_tokens=100000,
        chars_per_token=4,
        max_context_tokens=24576,
    )
    total = sum(estimate_tokens(m["content"], 4) for m in messages) + 2048
    assert total <= 24576
    assert len(messages) < 51


def test_system_prompt_injects_variation_and_kev_guide(tmp_path):
    conn = make_world(tmp_path)
    character = conn.execute("SELECT * FROM characters").fetchone()
    prompt = build_system_prompt(
        conn,
        character,
        datetime.fromisoformat("2087-03-15T20:30"),
        "La magie n'existe pas.",
        variation_notice="## Variation\nTes 3 dernières répliques ont la même forme.",
        kev_guide="Réponds en une ou deux phrases : pas de développement.",
    )
    assert "## Variation" in prompt
    assert "même forme" in prompt
    assert "## Guide de réponse" in prompt
    assert "Réponds en une ou deux phrases" in prompt
    assert "Varie la structure de tes répliques" in prompt


def test_journal_section_below_character_with_time_aid(tmp_path):
    from app.dates_fr import format_ago

    conn = make_world(tmp_path)
    character = conn.execute("SELECT * FROM characters").fetchone()
    session = conn.execute("INSERT INTO sessions (character_id) VALUES (?)", (character["id"],)).lastrowid
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, '2087-03-15T10:00', 'user', 'On ira au festival du quartier ?')",
        (session,),
    )
    conn.execute(
        "INSERT INTO interactions (timestamp_world, time_end, character_ids, location_id, summary, importance) "
        "VALUES ('2087-03-15T10:00', '2087-03-15T10:30', '1', 2, 'Mira et Jay ont parlé du festival', 2)"
    )
    conn.commit()

    now = datetime.fromisoformat("2087-03-15T20:30")
    prompt = build_system_prompt(conn, character, now, "", session_id=session)
    char_idx = prompt.index("## Personnage à incarner")
    journal_idx = prompt.index("## L'histoire de Mira (extraits du journal)")
    incarn_idx = prompt.index("## Comment incarner")
    assert char_idx < journal_idx < incarn_idx
    assert "Souvenirs pertinents" not in prompt
    assert "(échange)" in prompt
    assert "il y a" in prompt


def test_format_ago_uses_minutes_below_an_hour(tmp_path):
    from app.dates_fr import format_ago

    now = datetime.fromisoformat("2087-03-15T20:30")
    assert format_ago("2087-03-15T20:29", now) == "il y a une minute"
    assert format_ago("2087-03-15T20:07", now) == "il y a 23 minutes"
    assert format_ago("2087-03-15T19:00", now) == "il y a une heure"
    assert format_ago("2087-03-14T20:30", now) == "il y a un jour"
    assert format_ago("2087-03-01T20:30", now) == "il y a quelques semaines"
    assert format_ago("2087-01-29T20:30", now) == "il y a un mois"
    assert format_ago("2086-03-15T20:30", now) == "il y a une année"


def test_system_prompt_shows_location_occupants(tmp_path):
    conn = make_world(tmp_path)
    jay = conn.execute(
        "INSERT INTO characters (name, description, current_location_id) VALUES (?, ?, 2)",
        ("Jay", "Professeur"),
    ).lastrowid
    nyx = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Nyx', 2)"
    ).lastrowid
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, 2, '2087-03-15T18:00')",
        (jay,),
    )
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, 2, '2087-03-15T20:28')",
        (nyx,),
    )
    conn.commit()

    character = conn.execute("SELECT * FROM characters WHERE name = 'Mira'").fetchone()
    prompt = build_system_prompt(
        conn, character, datetime.fromisoformat("2087-03-15T20:30"), ""
    )
    assert "Personnes présentes ici : Jay (depuis quelques heures), Nyx (vient d'arriver)" in prompt
