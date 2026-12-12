from datetime import datetime

WEEKDAYS_FR = {1: "lundi", 2: "mardi", 3: "mercredi", 4: "jeudi", 5: "vendredi", 6: "samedi", 7: "dimanche"}
MONTHS_FR = {
    1: "janvier", 2: "février", 3: "mars", 4: "avril", 5: "mai", 6: "juin",
    7: "juillet", 8: "août", 9: "septembre", 10: "octobre", 11: "novembre", 12: "décembre",
}


def format_world_date(dt: datetime) -> str:
    return (
        f"{WEEKDAYS_FR[dt.isoweekday()]} {dt.day} {MONTHS_FR[dt.month]} {dt.year}, "
        f"{dt.strftime('%H:%M')}"
    )
