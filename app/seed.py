import argparse
import sqlite3

from .config import load_config
from .db import connect, init_world_state


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Initialise la base TownEngine avec un monde de départ.")
    parser.add_argument("--force", action="store_true", help="reseed même si la base contient déjà des données")
    args = parser.parse_args(argv)
    config = load_config()
    conn: sqlite3.Connection = connect(config.db_path)
    init_world_state(conn, config.world_start_time)
    if conn.execute("SELECT 1 FROM characters LIMIT 1").fetchone() is not None:
        if not args.force:
            print(f"Base déjà initialisée ({config.db_path}) : rien à faire. Utilisez --force pour resseeder.")
            return
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM events")
        conn.execute("DELETE FROM facts")
        conn.execute("DELETE FROM character_traits")
        conn.execute("DELETE FROM interactions")
        conn.execute("DELETE FROM location_history")
        conn.execute("DELETE FROM schedule_overrides")
        conn.execute("DELETE FROM schedules")
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM characters")
        conn.execute("DELETE FROM locations")
        conn.commit()

    lilas = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, NULL, ?)",
        ("Quartier des Lilas", "Quartier résidentiel et commerçant, pavés, cafés de niche."),
    ).lastrowid
    affaires = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, NULL, ?)",
        ("Quartier des Affaires", "Tours de verre, bureaux, monde salarié pressé."),
    ).lastrowid
    bar = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
        ("Bar Le Zinc", lilas, "Bar fumé et bondé le vendredi soir, comptoir en chêne, jukebox."),
    ).lastrowid
    biblio = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
        ("Bibliothèque municipale", lilas, "Silence, boiseries, une bibliothécaire qui connaît tout le monde."),
    ).lastrowid
    conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
        ("Épicerie du coin", lilas, "Ouverte tard, rayons serrés, le patron discute avec tout le monde."),
    )
    meridian = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
        ("Tour Meridian", affaires, "Tour de bureaux, open-space, badge obligatoire."),
    ).lastrowid
    mira_home = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
        ("Studio de Mira", lilas, "Petit studio encombré de livres d'histoire, vue sur les toits."),
    ).lastrowid
    tom_home = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
        ("Appartement de Tom", affaires, "Deux pièces minimalistes, trois écrans, plantes survivantes."),
    ).lastrowid
    lena_home = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
        ("Appartement de Léna", lilas, "Appartement chaleureux, thé en vrac, chat endormi sur le canapé."),
    ).lastrowid
    victor_home = conn.execute(
        "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
        ("Chambre de Victor", bar, "Pièce au-dessus du bar, rideaux toujours tirés."),
    ).lastrowid

    def add_character(name, description, personality, home, home_note, schedules):
        character_id = conn.execute(
            "INSERT INTO characters (name, description, personality, current_location_id, home_location_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (name, description, personality, home, home),
        ).lastrowid
        for days, start, end, location, activity in schedules:
            conn.execute(
                "INSERT INTO schedules (character_id, days, start_time, end_time, location_id, activity) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (character_id, days, start, end, location, activity),
            )
        conn.execute(
            "INSERT INTO location_history (character_id, location_id, start_time, note) VALUES (?, ?, ?, ?)",
            (character_id, home, config.world_start_time, home_note),
        )
        return character_id

    add_character(
        "Mira",
        "Serveuse au Bar Le Zinc, vingt-huit ans, ancienne étudiante en histoire.",
        "Franc-parler, curieuse, un ton ironique mais bienveillant.",
        mira_home,
        "profite de son week-end chez elle",
        [
            ("1,2,3,4,5", "10:00", "18:00", bar, "sert derrière le comptoir"),
            ("5", "18:00", "23:00", bar, "boit un verre avec les habitués"),
            ("6,7", "00:00", "23:59", mira_home, "profite de son week-end chez elle"),
        ],
    )
    add_character(
        "Tom",
        "Développeur à la Tour Meridian, trente-deux ans, caféinomane discret.",
        "Réservé, précis, humoriste involontaire.",
        tom_home,
        "grasse matinée",
        [
            ("1,2,3,4,5", "09:00", "17:00", meridian, "code au troisième étage"),
            ("5", "18:00", "22:00", bar, "apéro du vendredi avec l'équipe"),
            ("6", "14:00", "18:00", biblio, "lit au fond de la bibliothèque"),
            ("6,7", "00:00", "13:59", tom_home, "grasse matinée"),
            ("7", "14:00", "23:59", tom_home, "week-end tranquille"),
        ],
    )
    add_character(
        "Léna",
        "Bibliothécaire à la Bibliothèque municipale, quarante et un ans.",
        "Calme, observatrice, mémoire d'éléphant pour les retardataires.",
        lena_home,
        "repos, thé et romans",
        [
            ("2,3,4,5,6", "09:30", "18:00", biblio, "accueille les lecteurs"),
            ("1,7", "00:00", "23:59", lena_home, "repos, thé et romans"),
        ],
    )
    add_character(
        "Victor",
        "Patron du Bar Le Zinc, cinquante-cinq ans, connu de tout le quartier.",
        "Bavard, paternel, légèrement envahissant.",
        victor_home,
        "jour de fermeture",
        [
            ("1,2,3,4,5,6", "16:00", "23:59", bar, "gère le bar"),
            ("7", "00:00", "23:59", victor_home, "jour de fermeture"),
        ],
    )
    conn.commit()
    print(f"Base initialisée : {config.db_path}")


if __name__ == "__main__":
    main()
