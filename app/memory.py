import re
import sqlite3
from datetime import datetime

from .dates_fr import MONTHS_FR, format_ago
from .facts import memory_facts

STOPWORDS = {
    "elle", "elles", "encore", "était", "étée", "avoir", "avant", "avec", "bien", "cela",
    "cette", "comme", "dans", "depuis", "donc", "dont", "elle", "est", "être", "faire",
    "leurs", "mais", "même", "notre", "pour", "pourquoi", "quand", "quel", "quelle",
    "sont", "sort", "sous", "toute", "toutes", "très", "vient", "voilà", "votre",
}


def _keywords(text: str) -> set[str]:
    words = re.findall(r"[a-zàâäéèêëîïôöùûüç]{4,}", text.lower())
    return {w for w in words if w not in STOPWORDS}


def _fmt_date(iso: str) -> str:
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    return f"{dt.day} {MONTHS_FR[dt.month]} {dt.year} à {dt.strftime('%H:%M')}"


def _character_ids(raw: str) -> set[int]:
    return {int(part) for part in raw.split(",") if part.strip().isdigit()}


def relevant_memories(
    conn: sqlite3.Connection,
    character_id: int,
    now: datetime,
    context_words: set[str] | None = None,
    location_id: int | None = None,
    limit: int = 6,
) -> list[dict]:
    context_words = context_words or set()
    candidates: list[dict] = []

    for row in conn.execute(
        "SELECT * FROM interactions WHERE superseded_by IS NULL ORDER BY timestamp_world DESC LIMIT 200"
    ):
        if character_id not in _character_ids(row["character_ids"]):
            continue
        candidates.append(
            {
                "kind": "interaction",
                "row": row,
                "when": row["time_end"] or row["timestamp_world"],
                "importance": row["importance"],
                "location_id": row["location_id"],
                "summary": row["summary"],
            }
        )
    for row in memory_facts(conn, character_id, limit=200):
        candidates.append(
            {
                "kind": row["kind"] or "fact",
                "row": row,
                "when": row["end_time"] or row["start_time"],
                "importance": row["importance"] or 1,
                "location_id": row["location_id"],
                "summary": row["text"],
            }
        )

    scored = []
    for candidate in candidates:
        try:
            when = datetime.fromisoformat(candidate["when"])
        except (ValueError, TypeError):
            when = now
        days_ago = max(0.0, (now - when).total_seconds() / 86400)
        recency = max(0.0, 2.0 - days_ago / 14)
        location_bonus = 1.5 if location_id is not None and candidate["location_id"] == location_id else 0.0
        overlap = min(2.0, 0.5 * len(context_words & _keywords(candidate["summary"])))
        score = candidate["importance"] + recency + location_bonus + overlap
        scored.append((score, when, candidate))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    results = []
    for score, _when, candidate in scored[:limit]:
        row = candidate["row"]
        started = row["timestamp_world"] if "timestamp_world" in row.keys() else row["start_time"]
        results.append(
            {
                "kind": candidate["kind"],
                "when": started,
                "when_display": _fmt_date(started),
                "ago": format_ago(started, now),
                "summary": candidate["summary"],
                "importance": candidate["importance"],
                "score": round(score, 2),
            }
        )
    return results


def format_memories(memories: list[dict], title: str | None = None) -> str:
    if not memories:
        return ""
    labels = {"interaction": "échange", "fact": "fait", "state": "état", "belief": "croyance", "goal": "but"}
    heading = f"## {title}" if title else "Souvenirs pertinents (extraits de conversations passées) :"
    lines = [heading]
    for memory in memories:
        label = labels.get(memory["kind"], "fait")
        when = memory["when_display"]
        ago = memory.get("ago") or ""
        stamp = f"{when} — {ago}" if ago else when
        lines.append(f"- [{stamp}] ({label}) {memory['summary']}")
    return "\n".join(lines)
