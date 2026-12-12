import argparse
import sqlite3

from .config import load_config
from .db import connect, init_world_state


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialise la base TownEngine avec un monde de départ.")
    parser.add_argument("--force", action="store_true", help="reseed même si la base contient déjà des données")
    args = parser.parse_args()
    config = load_config()
    conn: sqlite3.Connection = connect(config.db_path)
    init_world_state(conn, config.world_start_time)
    if conn.execute("SELECT 1 FROM characters LIMIT 1").fetchone() is not None:
        if not args.force:
            print(f"Base déjà initialisée ({config.db_path}) : rien à faire. Utilisez --force pour resseeder.")
            return
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM events")
        conn.execute("DELETE FROM location_history")
        conn.execute("DELETE FROM schedule_overrides")
        conn.execute("DELETE FROM schedules")
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM characters")
        conn.execute("DELETE FROM locations")
        conn.commit()

    quartier = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, NULL, ?)",
        ("Quartier des Lilas", "Quartier résidentiel et commerçant, pavés, cafés de niche."),
    ).lastrowid
    bar = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
        ("Bar Le Zinc", quartier, "Bar fumé et bondé le vendredi soir, comptoir en chêne, jukebox."),
    ).lastrowid
    conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
        ("Bibliothèque municipale", quartier, "Silence, boiseries, une bibliothécaire qui connaît tout le monde."),
    )
    studio = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
        ("Studio de Mira", quartier, "Petit studio encombré de livres d'histoire, vue sur les toits."),
    ).lastrowid
    mira = conn.execute(
        "INSERT INTO characters (name, description, personality, current_location_id) VALUES (?, ?, ?, ?)",
        (
            "Mira",
            "Serveuse au Bar Le Zinc, vingt-huit ans, ancienne étudiante en histoire.",
            "Franc-parler, curieuse, un ton ironique mais bienveillant.",
            studio,
        ),
    ).lastrowid
    conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, location_id, activity) "
        "VALUES (?, '1,2,3,4,5', '10:00', '18:00', ?, 'sert derrière le comptoir')",
        (mira, bar),
    )
    conn.execute(
        "INSERT INTO schedules (character_id, days, start_time, end_time, location_id, activity) "
        "VALUES (?, '6,7', '00:00', '23:59', ?, 'profite de son week-end chez elle')",
        (mira, studio),
    )
    conn.execute(
        "INSERT INTO location_history (character_id, location_id, start_time, note) VALUES (?, ?, ?, ?)",
        (mira, studio, config.world_start_time, "profite de son week-end chez elle"),
    )
    conn.commit()
    print(f"Base initialisée : {config.db_path}")


if __name__ == "__main__":
    main()
