from app.db import connect
from app.seed import main as seed_main


def test_seed_builds_full_test_world(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text(
        '[world]\nstart_time = "2087-03-15T08:00"\nminutes_per_message = 2\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    seed_main([])

    conn = connect(tmp_path / "data" / "townengine.db")
    characters = {row["name"]: row for row in conn.execute("SELECT * FROM characters")}
    assert set(characters) == {"Mira", "Tom", "Léna", "Victor"}
    assert all(row["home_location_id"] is not None for row in characters.values())
    assert conn.execute("SELECT COUNT(*) AS n FROM schedules").fetchone()["n"] >= 8
    locations = {row["name"] for row in conn.execute("SELECT name FROM locations")}
    assert {"Bar Le Zinc", "Bibliothèque municipale", "Tour Meridian"} <= locations
    homes = {
        conn.execute(
            "SELECT l.name AS name FROM locations l WHERE l.id = ?", (row["home_location_id"],)
        ).fetchone()["name"]
        for row in characters.values()
    }
    assert len(homes) == 4
    for row in characters.values():
        open_row = conn.execute(
            "SELECT location_id FROM location_history WHERE character_id = ? AND end_time IS NULL",
            (row["id"],),
        ).fetchone()
        assert open_row["location_id"] == row["home_location_id"]
