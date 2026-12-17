import sqlite3

CONTEXT_KINDS = ("state", "belief", "goal")
JOURNAL_KINDS = ("fact", "mutation", "skip", "skip_global")


def add_fact(
    conn: sqlite3.Connection,
    text: str,
    start_time: str,
    kind: str = "fact",
    *,
    character_id: int | None = None,
    character_ids: str = "",
    end_time: str | None = None,
    location_id: int | None = None,
    importance: int = 1,
    superseded_by: int | None = None,
    source_message_start: int | None = None,
    source_message_end: int | None = None,
    model: str | None = None,
    prompt_version: int = 1,
) -> int:
    cursor = conn.execute(
        "INSERT INTO facts (character_id, character_ids, text, kind, start_time, end_time, location_id, "
        "importance, superseded_by, source_message_start, source_message_end, model, prompt_version) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            character_id,
            character_ids,
            text,
            kind,
            start_time,
            end_time,
            location_id,
            importance,
            superseded_by,
            source_message_start,
            source_message_end,
            model,
            prompt_version,
        ),
    )
    return cursor.lastrowid


def close_fact(conn: sqlite3.Connection, fact_id: int, end_time: str) -> bool:
    row = conn.execute("SELECT end_time FROM facts WHERE id = ?", (fact_id,)).fetchone()
    if row is None or row["end_time"] is not None:
        return False
    conn.execute("UPDATE facts SET end_time = ? WHERE id = ?", (end_time, fact_id))
    return True


def edit_fact(conn: sqlite3.Connection, fact_id: int, text: str, kind: str) -> bool:
    row = conn.execute("SELECT end_time FROM facts WHERE id = ?", (fact_id,)).fetchone()
    if row is None or row["end_time"] is not None:
        return False
    conn.execute("UPDATE facts SET text = ?, kind = ? WHERE id = ?", (text, kind, fact_id))
    return True


def query(
    conn: sqlite3.Connection,
    *,
    character_id: int | None = None,
    involving: int | None = None,
    kinds: tuple[str, ...] | None = None,
    open_only: bool = False,
    closed_only: bool = False,
    superseded_only: bool = True,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM facts WHERE 1=1"
    params: list[object] = []
    if superseded_only:
        sql += " AND superseded_by IS NULL"
    if character_id is not None:
        sql += " AND character_id = ?"
        params.append(character_id)
    if kinds:
        sql += " AND kind IN (" + ",".join("?" for _ in kinds) + ")"
        params.extend(kinds)
    if open_only:
        sql += " AND end_time IS NULL"
    if closed_only:
        sql += " AND end_time IS NOT NULL"
    sql += " ORDER BY start_time DESC, id DESC"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit * 5 if involving is not None else limit)
    rows = conn.execute(sql, params).fetchall()
    if involving is not None:
        rows = [r for r in rows if involving == r["character_id"] or involving in _ids(r["character_ids"])]
        if limit is not None:
            rows = rows[:limit]
    return rows


def memory_facts(conn: sqlite3.Connection, character_id: int, limit: int = 200) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT * FROM facts WHERE superseded_by IS NULL "
        "AND (kind = 'fact' OR end_time IS NOT NULL) "
        "AND kind NOT IN ('mutation', 'skip', 'skip_global') "
        "ORDER BY start_time DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [r for r in rows if character_id == r["character_id"] or character_id in _ids(r["character_ids"])]


def _ids(raw: str) -> set[int]:
    return {int(x) for x in (raw or "").split(",") if x.strip().isdigit()}
