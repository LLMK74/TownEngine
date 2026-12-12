import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .clock import Clock
from .config import Config, load_config
from .db import connect, init_world_state
from .kobold import LLMClient, LLMError
from .prompt import build_llm_messages, build_system_prompt, get_character

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class CharacterIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    personality: str = ""
    location_id: int | None = None


class SessionIn(BaseModel):
    character_id: int


class ChatIn(BaseModel):
    session_id: int
    role: str = "user"
    content: str = Field(min_length=1)


def create_app(config: Config, llm: LLMClient | None = None) -> FastAPI:
    app = FastAPI(title="TownEngine")
    conn = connect(config.db_path)
    init_world_state(conn, config.world_start_time)
    clock = Clock(conn)
    app.state.conn = conn
    app.state.clock = clock
    app.state.config = config
    app.state.llm = llm or LLMClient(config.llm_url, config.llm_model)

    def world_rules() -> str:
        try:
            return config.world_rules_file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""

    @app.get("/api/state")
    async def state():
        characters = conn.execute(
            "SELECT c.*, l.name AS location_name FROM characters c "
            "LEFT JOIN locations l ON l.id = c.current_location_id ORDER BY c.id"
        ).fetchall()
        return {
            "world_time": clock.now().isoformat(timespec="minutes"),
            "characters": [dict(row) for row in characters],
            "llm_url": config.llm_url,
        }

    @app.post("/api/characters")
    async def create_character(payload: CharacterIn):
        if payload.location_id is not None:
            if conn.execute("SELECT 1 FROM locations WHERE id = ?", (payload.location_id,)).fetchone() is None:
                raise HTTPException(404, "Lieu inconnu")
        cursor = conn.execute(
            "INSERT INTO characters (name, description, personality, current_location_id) VALUES (?, ?, ?, ?)",
            (payload.name, payload.description, payload.personality, payload.location_id),
        )
        conn.commit()
        return {"id": cursor.lastrowid}

    @app.post("/api/sessions")
    async def create_session(payload: SessionIn):
        if get_character(conn, payload.character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        cursor = conn.execute(
            "INSERT INTO sessions (character_id) VALUES (?)", (payload.character_id,)
        )
        conn.commit()
        return {"id": cursor.lastrowid}

    @app.get("/api/sessions/{session_id}/messages")
    async def list_messages(session_id: int):
        rows = conn.execute(
            "SELECT id, timestamp_world, role, content FROM messages WHERE session_id = ? ORDER BY id",
            (session_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    @app.post("/api/chat")
    async def chat(payload: ChatIn):
        if payload.role not in ("user", "narrator"):
            raise HTTPException(400, "role doit être 'user' ou 'narrator'")
        session = conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (payload.session_id,)
        ).fetchone()
        if session is None:
            raise HTTPException(404, "Session inconnue")
        character = get_character(conn, session["character_id"])
        if character is None:
            raise HTTPException(404, "Personnage inconnu")

        now = clock.now()
        conn.execute(
            "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, ?, ?, ?)",
            (payload.session_id, now.isoformat(timespec="minutes"), payload.role, payload.content),
        )
        conn.commit()

        system_prompt = build_system_prompt(conn, character, now, world_rules())
        llm_messages = build_llm_messages(
            conn,
            payload.session_id,
            system_prompt,
            config.recent_budget_tokens,
            config.chars_per_token,
        )

        async def event_stream():
            collected: list[str] = []
            yield sse({"type": "start", "world_time": now.isoformat(timespec="minutes")})
            try:
                async for delta in app.state.llm.stream_chat(llm_messages):
                    collected.append(delta)
                    yield sse({"type": "delta", "text": delta})
            except LLMError as exc:
                yield sse({"type": "error", "message": str(exc)})
                return
            content = "".join(collected)
            new_time = clock.advance(config.minutes_per_message)
            cursor = conn.execute(
                "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, ?, 'assistant', ?)",
                (payload.session_id, new_time.isoformat(timespec="minutes"), content),
            )
            conn.commit()
            yield sse(
                {
                    "type": "done",
                    "message": {
                        "id": cursor.lastrowid,
                        "timestamp_world": new_time.isoformat(timespec="minutes"),
                        "role": "assistant",
                        "content": content,
                    },
                    "world_time": new_time.isoformat(timespec="minutes"),
                }
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


def sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


config = load_config()
app = create_app(config)
