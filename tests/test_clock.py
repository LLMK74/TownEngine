from app.clock import Clock
from app.db import connect, init_world_state


def make_conn(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-15T08:00")
    return conn


def test_initial_time(tmp_path):
    clock = Clock(make_conn(tmp_path))
    assert clock.now().isoformat(timespec="minutes") == "2087-03-15T08:00"


def test_advance_minutes(tmp_path):
    clock = Clock(make_conn(tmp_path))
    assert clock.advance(90).isoformat(timespec="minutes") == "2087-03-15T09:30"
    assert clock.advance(30).isoformat(timespec="minutes") == "2087-03-15T10:00"


def test_advance_rolls_over_day(tmp_path):
    clock = Clock(make_conn(tmp_path))
    clock.set(clock.now().replace(hour=23, minute=50))
    assert clock.advance(20).isoformat(timespec="minutes") == "2087-03-16T00:10"
