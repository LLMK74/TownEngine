import asyncio
import json

from app.db import connect, init_world_state
from app.librarian import extract


class ScriptedLLM:
    def __init__(self, reply):
        self.reply = reply

    async def stream_chat(self, messages, max_tokens=1024, **kwargs):
        yield self.reply


def test_librarian_attributes_user_messages_to_persona(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-16T08:00")
    bar = conn.execute("INSERT INTO locations (name) VALUES ('Bar Le Zinc')").lastrowid
    mira = conn.execute("INSERT INTO characters (name, current_location_id) VALUES ('Mira', ?)", (bar,)).lastrowid
    alex = conn.execute(
        "INSERT INTO characters (name, current_location_id, is_user) VALUES ('Alex', ?, 1)", (bar,)
    ).lastrowid
    session = conn.execute("INSERT INTO sessions (character_id) VALUES (?)", (mira,)).lastrowid
    conn.execute(
        "INSERT INTO session_characters (session_id, character_id, position) VALUES (?, ?, 0)",
        (session, alex),
    )
    conn.execute(
        "INSERT INTO session_characters (session_id, character_id, position) VALUES (?, ?, 1)",
        (session, mira),
    )
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content, character_id) "
        "VALUES (?, '2087-03-16T10:30', 'user', 'On ira au festival ?', ?)",
        (session, alex),
    )
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content, character_id) "
        "VALUES (?, '2087-03-16T10:35', 'assistant', 'Bonne idée, je viens.', ?)",
        (session, mira),
    )
    conn.commit()

    reply = json.dumps(
        {
            "interactions": [
                {
                    "characters": ["Alex", "Mira"],
                    "start": "2087-03-16T10:30",
                    "end": "2087-03-16T11:00",
                    "location": "Bar Le Zinc",
                    "summary": "Alex et Mira ont parlé du festival",
                    "importance": 2,
                }
            ],
            "events": [],
        },
        ensure_ascii=False,
    )
    result = asyncio.run(extract(conn, ScriptedLLM(reply), session, "local"))
    assert result["interactions"] == 1

    names = {
        row["id"]: row["name"]
        for row in conn.execute("SELECT id, name FROM characters").fetchall()
    }
    rows = conn.execute("SELECT character_ids FROM interactions").fetchall()
    ids = [int(x) for x in rows[0][0].split(",")]
    assert sorted(names[i] for i in ids) == ["Alex", "Mira"]


def test_librarian_assistant_author_uses_message_character(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_world_state(conn, "2087-03-16T08:00")
    mira = conn.execute("INSERT INTO characters (name) VALUES ('Mira')").lastrowid
    tom = conn.execute("INSERT INTO characters (name) VALUES ('Tom')").lastrowid
    session = conn.execute("INSERT INTO sessions (character_id) VALUES (?)", (mira,)).lastrowid
    conn.execute(
        "INSERT INTO session_characters (session_id, character_id, position) VALUES (?, ?, 0)",
        (session, mira),
    )
    conn.execute(
        "INSERT INTO session_characters (session_id, character_id, position) VALUES (?, ?, 1)",
        (session, tom),
    )
    conn.execute(
        "INSERT INTO messages (session_id, timestamp_world, role, content, character_id) "
        "VALUES (?, '2087-03-16T10:35', 'assistant', 'Salut, je passe.', ?)",
        (session, tom),
    )
    conn.commit()

    class CaptureLLM:
        async def stream_chat(self, messages, max_tokens=1024, **kwargs):
            capture.append(messages[-1]["content"])
            yield "{}"

    capture = []
    asyncio.run(extract(conn, CaptureLLM(), session, "local"))
    assert "Tom : Salut, je passe." in capture[0]
