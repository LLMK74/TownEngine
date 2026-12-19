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


def format_elapsed(start: str, now: datetime) -> str:
    try:
        start_dt = datetime.fromisoformat(start)
    except (TypeError, ValueError):
        return ""
    seconds = max(0.0, (now - start_dt).total_seconds())
    minutes = seconds / 60
    if minutes < 2:
        return "une minute"
    if minutes < 60:
        return "quelques minutes"
    hours = minutes / 60
    if hours < 2:
        return "une heure"
    if hours < 24:
        return "quelques heures"
    days = hours / 24
    if days < 2:
        return "un jour"
    if days < 7:
        return "quelques jours"
    if days < 14:
        return "une semaine"
    if days < 30:
        return "quelques semaines"
    if days < 60:
        return "un mois"
    if days < 330:
        return "quelques mois"
    if days < 700:
        return "une année"
    return "quelques années"


def elapsed_minutes(start: str, now: datetime) -> float | None:
    try:
        start_dt = datetime.fromisoformat(start)
    except (TypeError, ValueError):
        return None
    return max(0.0, (now - start_dt).total_seconds()) / 60


def format_ago(start: str, now: datetime) -> str:
    try:
        start_dt = datetime.fromisoformat(start)
    except (TypeError, ValueError):
        return ""
    seconds = max(0.0, (now - start_dt).total_seconds())
    if seconds < 3600:
        minutes = round(seconds / 60)
        if minutes <= 1:
            return "il y a une minute"
        return f"il y a {minutes} minutes"
    elapsed = format_elapsed(start, now)
    return f"il y a {elapsed}" if elapsed else ""
