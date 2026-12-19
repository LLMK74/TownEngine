from datetime import datetime, time, timedelta

import sqlite3

DAY_NAMES = {1: "lun", 2: "mar", 3: "mer", 4: "jeu", 5: "ven", 6: "sam", 7: "dim"}


def parse_hhmm(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def iso_minutes(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


def open_position(conn: sqlite3.Connection, character_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM location_history WHERE character_id = ? AND end_time IS NULL "
        "ORDER BY id DESC LIMIT 1",
        (character_id,),
    ).fetchone()


def resolve_since(
    conn: sqlite3.Connection, character_id: int, dt: datetime
) -> tuple[int | None, str | None, str, datetime | None]:
    day = dt.strftime("%Y-%m-%d")
    moment = dt.time()
    overrides = conn.execute(
        "SELECT * FROM schedule_overrides WHERE character_id = ? AND date_start <= ? AND date_end >= ? "
        "ORDER BY id DESC",
        (character_id, day, day),
    ).fetchall()
    for override in overrides:
        if override["start_time"] and override["end_time"]:
            if not (parse_hhmm(override["start_time"]) <= moment < parse_hhmm(override["end_time"])):
                continue
        base = datetime.strptime(override["date_start"], "%Y-%m-%d").date()
        if base < dt.date():
            base = dt.date()
        start = (
            datetime.combine(base, parse_hhmm(override["start_time"]))
            if override["start_time"]
            else datetime.combine(base, time.min)
        )
        return override["location_id"], override["activity"] or None, "override", start
    weekday = dt.isoweekday()
    for rule in conn.execute(
        "SELECT * FROM schedules WHERE character_id = ? ORDER BY id", (character_id,)
    ):
        days = {int(d) for d in rule["days"].split(",") if d.strip()}
        if weekday in days and parse_hhmm(rule["start_time"]) <= moment < parse_hhmm(rule["end_time"]):
            start = datetime.combine(dt.date(), parse_hhmm(rule["start_time"]))
            return rule["location_id"], rule["activity"] or None, "schedule", start
    character = conn.execute(
        "SELECT home_location_id FROM characters WHERE id = ?", (character_id,)
    ).fetchone()
    if character is not None and character["home_location_id"] is not None:
        return character["home_location_id"], None, "home", None
    return None, None, "position", None


def resolve_at(conn: sqlite3.Connection, character_id: int, dt: datetime) -> tuple[int | None, str | None, str]:
    location, activity, kind, _start = resolve_since(conn, character_id, dt)
    return location, activity, kind


def plan_interval(
    conn: sqlite3.Connection, character_id: int, t0: datetime, t1: datetime
) -> list[list]:
    bounds = {t0, t1}
    for table, has_days in (("schedules", True), ("schedule_overrides", False)):
        for rule in conn.execute(
            f"SELECT * FROM {table} WHERE character_id = ?", (character_id,)
        ):
            if has_days:
                marks = (parse_hhmm(rule["start_time"]), parse_hhmm(rule["end_time"]))
                first_day, last_day = t0.date(), t1.date()
            else:
                if not (rule["start_time"] and rule["end_time"]):
                    continue
                marks = (parse_hhmm(rule["start_time"]), parse_hhmm(rule["end_time"]))
                first_day = max(t0.date(), datetime.strptime(rule["date_start"], "%Y-%m-%d").date())
                last_day = min(t1.date(), datetime.strptime(rule["date_end"], "%Y-%m-%d").date())
            day = first_day
            while day <= last_day:
                for moment in marks:
                    candidate = datetime.combine(day, moment)
                    if t0 < candidate < t1:
                        bounds.add(candidate)
                day += timedelta(days=1)
    marks = sorted(bounds)
    merged: list[list] = []
    for start, end in zip(marks, marks[1:]):
        location, activity, kind = resolve_at(conn, character_id, start + (end - start) / 2)
        if merged and merged[-1][2] == location and merged[-1][3] == activity:
            merged[-1][1] = end
        else:
            merged.append([start, end, location, activity, kind])
    return merged


def commit_positions(
    conn: sqlite3.Connection, character_id: int, plan: list[list]
) -> int | None:
    open_row = open_position(conn, character_id)
    current = open_row["location_id"] if open_row else None
    final = current
    for start, _end, location, activity, _kind in plan:
        if location is None or location == current:
            continue
        if open_row is not None:
            conn.execute(
                "UPDATE location_history SET end_time = ? WHERE id = ?",
                (iso_minutes(start), open_row["id"]),
            )
        cursor = conn.execute(
            "INSERT INTO location_history (character_id, location_id, start_time, note) VALUES (?, ?, ?, ?)",
            (character_id, location, iso_minutes(start), activity or ""),
        )
        open_row = conn.execute(
            "SELECT * FROM location_history WHERE id = ?", (cursor.lastrowid,)
        ).fetchone()
        current = location
    if plan and plan[-1][2] is not None:
        final = plan[-1][2]
    if final is not None:
        conn.execute(
            "UPDATE characters SET current_location_id = ? WHERE id = ?",
            (final, character_id),
        )
    return final


def advance_world(conn: sqlite3.Connection, t0: datetime, t1: datetime) -> dict[int, list[list]]:
    moves: dict[int, list[list]] = {}
    for row in conn.execute("SELECT id FROM characters ORDER BY id"):
        plan = plan_interval(conn, row["id"], t0, t1)
        commit_positions(conn, row["id"], plan)
        moves[row["id"]] = plan
    conn.commit()
    return moves


def describe_plan(conn: sqlite3.Connection, character_name: str, plan: list[list]) -> list[str]:
    lines = []
    for start, end, location, activity, _kind in plan:
        if location is None:
            where = "reste où il est"
        else:
            row = conn.execute("SELECT name FROM locations WHERE id = ?", (location,)).fetchone()
            where = row["name"] if row else "lieu inconnu"
        label = f"{character_name} : {start.strftime('%H:%M')}–{end.strftime('%H:%M')} — {where}"
        if activity:
            label += f" ({activity})"
        lines.append(label)
    return lines


def format_days(days: str) -> str:
    numbers = sorted(int(d) for d in days.split(",") if d.strip())
    if numbers == [1, 2, 3, 4, 5]:
        return "lun–ven"
    if numbers == [6, 7]:
        return "week-end"
    if numbers == [1, 2, 3, 4, 5, 6, 7]:
        return "tous les jours"
    return ", ".join(DAY_NAMES[n] for n in numbers if n in DAY_NAMES)


def schedule_summary(conn: sqlite3.Connection, character_id: int, now: datetime) -> str:
    rules = conn.execute(
        "SELECT s.*, l.name AS location_name FROM schedules s "
        "LEFT JOIN locations l ON l.id = s.location_id WHERE s.character_id = ? ORDER BY s.id",
        (character_id,),
    ).fetchall()
    if not rules:
        return ""
    lines = ["Emploi du temps hebdomadaire :"]
    for rule in rules:
        where = rule["location_name"] or "lieu inconnu"
        line = f"- {format_days(rule['days'])} {rule['start_time']}–{rule['end_time']} : {where}"
        if rule["activity"]:
            line += f" ({rule['activity']})"
        lines.append(line)
    overrides = conn.execute(
        "SELECT * FROM schedule_overrides WHERE character_id = ? AND date_end >= ? ORDER BY date_start",
        (character_id, now.strftime("%Y-%m-%d")),
    ).fetchall()
    for override in overrides:
        slot = (
            f" {override['start_time']}-{override['end_time']}"
            if override["start_time"] and override["end_time"]
            else ""
        )
        lines.append(
            f"- Exception du {override['date_start']} au {override['date_end']}{slot}: "
            f"{override['reason'] or override['activity'] or 'absence'}"
        )
    return "\n".join(lines)
