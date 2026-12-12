import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from datetime import datetime, timedelta

from .clock import Clock
from .config import Config, load_config
from .db import connect, init_world_state
from .kobold import LLMClient, LLMError
from .librarian import extract as librarian_extract
from .prompt import build_llm_messages, build_system_prompt, get_character
from .schedule import advance_world, iso_minutes
from .skip import (
    build_global_messages,
    build_skip_messages,
    fallback_summary,
    find_copresence,
    parse_global_reply,
    record_global_interactions,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class CharacterIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    personality: str = ""
    location_id: int | None = None
    home_location_id: int | None = None


class SessionIn(BaseModel):
    character_id: int


class ChatIn(BaseModel):
    session_id: int
    role: str = "user"
    content: str = Field(min_length=1)


class LocationIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    parent_id: int | None = None
    description: str = ""


class LocationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None


class ScheduleIn(BaseModel):
    days: str = Field(pattern=r"^([1-7])(,[1-7])*$")
    start_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    location_id: int | None = None
    activity: str = ""


class OverrideIn(BaseModel):
    date_start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    date_end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    location_id: int | None = None
    activity: str = ""
    reason: str = ""


class AdvanceIn(BaseModel):
    minutes: int = Field(gt=0, le=24 * 60 * 30)


class SkipIn(BaseModel):
    session_id: int
    minutes: int = Field(gt=0, le=24 * 60 * 30)


class SkipGlobalIn(BaseModel):
    minutes: int = Field(gt=0, le=24 * 60 * 30)
    session_id: int | None = None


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
            check_location(payload.location_id)
        if payload.home_location_id is not None:
            check_location(payload.home_location_id)
        cursor = conn.execute(
            "INSERT INTO characters (name, description, personality, current_location_id, home_location_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (payload.name, payload.description, payload.personality, payload.location_id, payload.home_location_id),
        )
        if payload.location_id is not None:
            conn.execute(
                "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, ?, ?)",
                (cursor.lastrowid, payload.location_id, clock.now().isoformat(timespec="minutes")),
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
        if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
            raise HTTPException(404, "Session inconnue")
        rows = conn.execute(
            "SELECT id, timestamp_world, role, content FROM messages WHERE session_id = ? ORDER BY id",
            (session_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def check_location(location_id: int | None) -> None:
        if location_id is not None and conn.execute(
            "SELECT 1 FROM locations WHERE id = ?", (location_id,)
        ).fetchone() is None:
            raise HTTPException(404, "Lieu inconnu")

    @app.get("/api/locations")
    async def list_locations():
        rows = conn.execute(
            "SELECT id, name, parent_id, description FROM locations ORDER BY name"
        ).fetchall()
        return [dict(row) for row in rows]

    @app.post("/api/locations")
    async def create_location(payload: LocationIn):
        check_location(payload.parent_id)
        cursor = conn.execute(
            "INSERT INTO locations (name, parent_id, description) VALUES (?, ?, ?)",
            (payload.name, payload.parent_id, payload.description),
        )
        conn.commit()
        return {"id": cursor.lastrowid}

    @app.patch("/api/locations/{location_id}")
    async def update_location(location_id: int, payload: LocationUpdate):
        if conn.execute("SELECT 1 FROM locations WHERE id = ?", (location_id,)).fetchone() is None:
            raise HTTPException(404, "Lieu inconnu")
        if payload.name is not None:
            conn.execute("UPDATE locations SET name = ? WHERE id = ?", (payload.name, location_id))
        if payload.description is not None:
            conn.execute(
                "UPDATE locations SET description = ? WHERE id = ?", (payload.description, location_id)
            )
        conn.commit()
        return {"ok": True}

    @app.get("/api/characters/{character_id}/schedules")
    async def list_schedules(character_id: int):
        rules = conn.execute(
            "SELECT * FROM schedules WHERE character_id = ? ORDER BY id", (character_id,)
        ).fetchall()
        overrides = conn.execute(
            "SELECT * FROM schedule_overrides WHERE character_id = ? ORDER BY date_start, id",
            (character_id,),
        ).fetchall()
        return {
            "schedules": [dict(row) for row in rules],
            "overrides": [dict(row) for row in overrides],
        }

    @app.post("/api/characters/{character_id}/schedules")
    async def create_schedule(character_id: int, payload: ScheduleIn):
        if get_character(conn, character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        check_location(payload.location_id)
        cursor = conn.execute(
            "INSERT INTO schedules (character_id, days, start_time, end_time, location_id, activity) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (character_id, payload.days, payload.start_time, payload.end_time, payload.location_id, payload.activity),
        )
        conn.commit()
        return {"id": cursor.lastrowid}

    @app.delete("/api/schedules/{schedule_id}")
    async def delete_schedule(schedule_id: int):
        conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
        conn.commit()
        return {"ok": True}

    @app.post("/api/characters/{character_id}/overrides")
    async def create_override(character_id: int, payload: OverrideIn):
        if get_character(conn, character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        check_location(payload.location_id)
        cursor = conn.execute(
            "INSERT INTO schedule_overrides (character_id, date_start, date_end, location_id, activity, reason) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (character_id, payload.date_start, payload.date_end, payload.location_id, payload.activity, payload.reason),
        )
        conn.commit()
        return {"id": cursor.lastrowid}

    @app.delete("/api/overrides/{override_id}")
    async def delete_override(override_id: int):
        conn.execute("DELETE FROM schedule_overrides WHERE id = ?", (override_id,))
        conn.commit()
        return {"ok": True}

    @app.post("/api/time/advance")
    async def advance_time(payload: AdvanceIn):
        t0 = clock.now()
        t1 = t0 + timedelta(minutes=payload.minutes)
        advance_world(conn, t0, t1)
        clock.set(t1)
        return {"world_time": iso_minutes(t1)}

    @app.get("/api/events")
    async def list_events(limit: int = 30):
        rows = conn.execute(
            "SELECT * FROM events WHERE superseded_by IS NULL ORDER BY timestamp_world DESC, id DESC LIMIT ?",
            (min(limit, 200),),
        ).fetchall()
        return [dict(row) for row in rows]

    @app.post("/api/sessions/{session_id}/extract")
    async def extract_session(session_id: int):
        session = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if session is None:
            raise HTTPException(404, "Session inconnue")
        try:
            result = await librarian_extract(conn, app.state.llm, session_id, config.llm_model)
        except LLMError as exc:
            raise HTTPException(502, f"LLM injoignable : {exc}")
        return result

    @app.get("/api/interactions")
    async def list_interactions(limit: int = 30):
        rows = conn.execute(
            "SELECT * FROM interactions WHERE superseded_by IS NULL "
            "ORDER BY timestamp_world DESC, id DESC LIMIT ?",
            (min(limit, 200),),
        ).fetchall()
        return [dict(row) for row in rows]

    @app.post("/api/skip/local")
    async def skip_local(payload: SkipIn):
        session = conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (payload.session_id,)
        ).fetchone()
        if session is None:
            raise HTTPException(404, "Session inconnue")
        character = get_character(conn, session["character_id"])
        if character is None:
            raise HTTPException(404, "Personnage inconnu")

        t0 = clock.now()
        t1 = t0 + timedelta(minutes=payload.minutes)

        async def event_stream():
            collected: list[str] = []
            yield sse({"type": "start", "world_time": iso_minutes(t0)})
            yield sse({"type": "status", "text": "Extraction des faits de la discussion…"})
            try:
                await librarian_extract(conn, app.state.llm, payload.session_id, config.llm_model)
            except Exception:
                pass
            yield sse({"type": "status", "text": "Simulation des déplacements…"})
            moves = advance_world(conn, t0, t1)
            clock.set(t1)
            skip_messages = build_skip_messages(conn, moves, t0, t1)
            try:
                async for delta in app.state.llm.stream_chat(skip_messages):
                    collected.append(delta)
                    yield sse({"type": "delta", "text": delta})
            except Exception as exc:
                note = f"{exc}" if isinstance(exc, LLMError) else "erreur inattendue du LLM"
                collected = [f"(simulation déterministe, LLM indisponible : {note}) "]
            content = "".join(collected).strip() or fallback_summary(conn, moves)
            hours, minutes = divmod(payload.minutes, 60)
            label = f"Saut de {hours} h {minutes:02d} ({iso_minutes(t0)} → {iso_minutes(t1)}) : {content}"
            conn.execute(
                "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, ?, 'narrator', ?)",
                (payload.session_id, iso_minutes(t1), label),
            )
            conn.execute(
                "INSERT INTO events (timestamp_world, time_end, kind, character_ids, summary) VALUES (?, ?, 'skip', ?, ?)",
                (iso_minutes(t0), iso_minutes(t1), str(session["character_id"]), content),
            )
            conn.commit()
            yield sse(
                {
                    "type": "done",
                    "message": {"timestamp_world": iso_minutes(t1), "role": "narrator", "content": label},
                    "world_time": iso_minutes(t1),
                }
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.post("/api/skip/global")
    async def skip_global(payload: SkipGlobalIn):
        if payload.session_id is not None and conn.execute(
            "SELECT 1 FROM sessions WHERE id = ?", (payload.session_id,)
        ).fetchone() is None:
            raise HTTPException(404, "Session inconnue")

        t0 = clock.now()
        t1 = t0 + timedelta(minutes=payload.minutes)

        async def event_stream():
            collected: list[str] = []
            yield sse({"type": "start", "world_time": iso_minutes(t0)})
            yield sse({"type": "status", "text": "Extraction des faits de toutes les sessions…"})
            for session in conn.execute("SELECT id FROM sessions").fetchall():
                try:
                    await librarian_extract(conn, app.state.llm, session["id"], config.llm_model)
                except Exception:
                    pass
            yield sse({"type": "status", "text": "Simulation des déplacements du monde…"})
            moves = advance_world(conn, t0, t1)
            clock.set(t1)
            meetings = find_copresence(moves)
            global_messages = build_global_messages(conn, moves, meetings, t0, t1)
            yield sse({"type": "status", "text": "Simulation du monde en cours…"})
            try:
                async for delta in app.state.llm.stream_chat(global_messages):
                    collected.append(delta)
            except Exception as exc:
                note = f"{exc}" if isinstance(exc, LLMError) else "erreur inattendue du LLM"
                collected = [f"(simulation déterministe, LLM indisponible : {note}) "]
            resume, entries = parse_global_reply("".join(collected))
            if entries:
                recorded = record_global_interactions(conn, entries, meetings, config.llm_model)
            else:
                recorded = 0
            if not resume:
                resume = fallback_summary(conn, moves)
            hours, minutes = divmod(payload.minutes, 60)
            label = f"Saut global de {hours} h {minutes:02d} ({iso_minutes(t0)} → {iso_minutes(t1)}) : {resume}"
            conn.execute(
                "INSERT INTO events (timestamp_world, time_end, kind, character_ids, summary) VALUES (?, ?, 'skip_global', '', ?)",
                (iso_minutes(t0), iso_minutes(t1), resume),
            )
            if payload.session_id is not None:
                conn.execute(
                    "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, ?, 'narrator', ?)",
                    (payload.session_id, iso_minutes(t1), label),
                )
            conn.commit()
            yield sse(
                {
                    "type": "done",
                    "message": {"timestamp_world": iso_minutes(t1), "role": "narrator", "content": label},
                    "world_time": iso_minutes(t1),
                    "interactions": recorded,
                }
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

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

        system_prompt = build_system_prompt(conn, character, now, world_rules(), session_id=payload.session_id)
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
