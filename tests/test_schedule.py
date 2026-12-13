from datetime import datetime

from app.db import connect, init_world_state
from app.schedule import (
    advance_world,
    commit_positions,
    format_days,
    open_position,
    plan_interval,
    resolve_at,
    schedule_summary,
)


def make_world(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-16T08:00")
    quartier = conn.execute(
        "INSERT INTO locations (name) VALUES ('Quartier des Lilas')"
    ).lastrowid
    bar = conn.execute(
        "INSERT INTO locations (name, parent_id) VALUES ('Bar Le Zinc', ?)", (quartier,)
    ).lastrowid
    office = conn.execute(
        "INSERT INTO locations (name, parent_id) VALUES ('Bureau Acme', ?)", (quartier,)
    ).lastrowid
    mira = conn.execute(
        "INSERT INTO characters (name, current_location_id) VALUES ('Mira', ?)", (bar,)
    ).lastrowid
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, ?, '2087-03-15T20:00')",
        (mira, bar),
    )
    conn.commit()
    return conn, mira, bar, office


def test_resolve_at_matches_weekday_and_hours(tmp_path):
    conn, mira, bar, office = make_world(tmp_path)
    conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, location_id, activity) "
        "VALUES (?, '1,2,3,4,5,6,7', '09:00', '17:00', ?, 'travaille')",
        (mira, office),
    )
    conn.commit()
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-16T10:30")) == (office, "travaille", "schedule")
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-16T08:00")) == (None, None, "position")
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-16T20:00")) == (None, None, "position")


def test_schedule_summary_filters_overrides_with_world_time(tmp_path):
    conn, mira, bar, office = make_world(tmp_path)
    conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, location_id) "
        "VALUES (?, '1,2,3,4,5,6,7', '09:00', '17:00', ?)",
        (mira, office),
    )
    conn.execute(
        "INSERT INTO schedule_overrides (character_id, date_start, date_end, location_id, reason) "
        "VALUES (?, '2087-03-10', '2087-03-12', ?, 'malade')",
        (mira, bar),
    )
    conn.execute(
        "INSERT INTO schedule_overrides (character_id, date_start, date_end, location_id, reason) "
        "VALUES (?, '2087-03-18', '2087-03-19', ?, 'voyage')",
        (mira, bar),
    )
    conn.commit()
    summary = schedule_summary(conn, mira, datetime.fromisoformat("2087-03-16T08:00"))
    assert "voyage" in summary
    assert "malade" not in summary


def test_override_wins_over_schedule(tmp_path):
    conn, mira, bar, office = make_world(tmp_path)
    conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, location_id) "
        "VALUES (?, '1,2,3,4,5,6,7', '09:00', '17:00', ?)",
        (mira, office),
    )
    conn.execute(
        "INSERT INTO schedule_overrides (character_id, date_start, date_end, location_id, reason) "
        "VALUES (?, '2087-03-16', '2087-03-20', NULL, 'enlevée')",
        (mira,),
    )
    conn.commit()
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-16T10:30")) == (None, None, "override")
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-23T10:30"))[2] == "schedule"


def test_plan_interval_segments(tmp_path):
    conn, mira, bar, office = make_world(tmp_path)
    conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, location_id, activity) "
        "VALUES (?, '1,2,3,4,5,6,7', '09:00', '17:00', ?, 'travaille')",
        (mira, office),
    )
    conn.commit()
    plan = plan_interval(conn, mira, datetime.fromisoformat("2087-03-16T08:00"), datetime.fromisoformat("2087-03-16T12:00"))
    assert [(str(s), str(e), loc) for s, e, loc, _a, _k in plan] == [
        ("2087-03-16 08:00:00", "2087-03-16 09:00:00", None),
        ("2087-03-16 09:00:00", "2087-03-16 12:00:00", office),
    ]


def test_commit_positions_closes_and_opens(tmp_path):
    conn, mira, bar, office = make_world(tmp_path)
    plan = [
        [datetime.fromisoformat("2087-03-16T08:00"), datetime.fromisoformat("2087-03-16T09:00"), bar, None, "position"],
        [datetime.fromisoformat("2087-03-16T09:00"), datetime.fromisoformat("2087-03-16T17:00"), office, "travaille", "schedule"],
    ]
    commit_positions(conn, mira, plan)
    conn.commit()
    rows = conn.execute(
        "SELECT location_id, start_time, end_time FROM location_history WHERE character_id = ? ORDER BY id",
        (mira,),
    ).fetchall()
    assert [(r["location_id"], r["end_time"] is None) for r in rows] == [(bar, False), (office, True)]
    assert conn.execute("SELECT current_location_id FROM characters WHERE id = ?", (mira,)).fetchone()["current_location_id"] == office


def test_advance_world_moves_and_keeps_single_open_row(tmp_path):
    conn, mira, bar, office = make_world(tmp_path)
    conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, location_id) "
        "VALUES (?, '1,2,3,4,5', '09:00', '17:00', ?)",
        (mira, office),
    )
    conn.commit()
    advance_world(conn, datetime.fromisoformat("2087-03-16T08:00"), datetime.fromisoformat("2087-03-16T12:00"))
    advance_world(conn, datetime.fromisoformat("2087-03-16T12:00"), datetime.fromisoformat("2087-03-16T18:00"))
    open_rows = conn.execute(
        "SELECT COUNT(*) AS n FROM location_history WHERE character_id = ? AND end_time IS NULL",
        (mira,),
    ).fetchone()["n"]
    assert open_rows == 1
    assert conn.execute("SELECT current_location_id FROM characters WHERE id = ?", (mira,)).fetchone()["current_location_id"] == bar


def test_format_days():
    assert format_days("1,2,3,4,5") == "lun–ven"
    assert format_days("6,7") == "week-end"
    assert format_days("1,3,5") == "lun, mer, ven"


def test_no_rule_falls_back_to_home(tmp_path):
    conn, mira, bar, office = make_world(tmp_path)
    home = conn.execute("INSERT INTO locations (name) VALUES ('Studio de Mira')").lastrowid
    conn.execute("UPDATE characters SET home_location_id = ? WHERE id = ?", (home, mira))
    conn.commit()
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-16T12:00")) == (home, None, "home")
    plan = plan_interval(conn, mira, datetime.fromisoformat("2087-03-16T11:00"), datetime.fromisoformat("2087-03-16T12:00"))
    commit_positions(conn, mira, plan)
    conn.commit()
    assert conn.execute(
        "SELECT current_location_id FROM characters WHERE id = ?", (mira,)
    ).fetchone()["current_location_id"] == home
    assert conn.execute(
        "SELECT location_id FROM location_history WHERE character_id = ? AND end_time IS NULL", (mira,)
    ).fetchone()["location_id"] == home


def test_without_home_character_stays(tmp_path):
    conn, mira, bar, office = make_world(tmp_path)
    assert resolve_at(conn, mira, datetime.fromisoformat("2087-03-16T12:00")) == (None, None, "position")
