import sqlite3
from datetime import datetime, timedelta


class Clock:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def now(self) -> datetime:
        row = self.conn.execute("SELECT world_time FROM world_state WHERE id = 1").fetchone()
        return datetime.fromisoformat(row["world_time"])

    def set(self, value: datetime) -> None:
        self.conn.execute(
            "UPDATE world_state SET world_time = ? WHERE id = 1",
            (value.replace(second=0, microsecond=0).isoformat(timespec="minutes"),),
        )
        self.conn.commit()

    def advance(self, minutes: int) -> datetime:
        value = self.now() + timedelta(minutes=minutes)
        self.set(value)
        return value
