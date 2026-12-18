import asyncio
import json
import logging
import sqlite3
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from datetime import datetime, timedelta

from .clock import Clock

logger = logging.getLogger("townengine")
from .config import Config, load_config
from .db import connect, init_world_state
from .facts import add_fact, close_fact, edit_fact
from .facts import query as query_facts
from .designer import (
    apply_adaptation,
    apply_design,
    build_adapter_messages,
    build_designer_messages,
    build_research_messages,
    parse_design,
    parse_notes,
)
from .kobold import LLMClient, LLMError
from .kev import KevController, KevError, build_state, guidance_text, parse_guidance
from .variation import build_variation_notice
from .librarian import apply_proposals as librarian_apply
from .librarian import extract as librarian_extract
from .librarian import propose as librarian_propose
from .mutator import apply_mutation, build_mutator_messages, parse_mutation_list, record_rejected
from .prompt import (
    build_llm_messages,
    build_system_prompt,
    get_character,
    location_path,
    session_participants,
    strip_speaker_prefix,
)
from .schedule import advance_world, iso_minutes
from .skip import (
    build_global_messages,
    build_triage_messages,
    build_skip_messages,
    fallback_summary,
    find_copresence,
    parse_triage_reply,
    parse_global_reply,
    record_global_interactions,
)
from .worlds import bootstrap, load_registry, save_registry, unique_path, world_entries

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class CharacterGenIn(BaseModel):
    instruction: str = Field(min_length=1)


class CharacterIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    personality: str = ""
    location_id: int | None = None
    home_location_id: int | None = None
    is_user: bool = False


class CharacterAdaptIn(BaseModel):
    instruction: str = Field(min_length=1, max_length=2000)


class CharacterUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = None
    personality: str | None = None
    home_location_id: int | None = None
    is_user: bool | None = None


class CharacterMoveIn(BaseModel):
    location_id: int
    reason: str = ""


class TraitIn(BaseModel):
    trait: str = Field(min_length=1, max_length=500)
    kind: str = Field(default="state", max_length=40)


class SessionIn(BaseModel):
    character_id: int | None = None
    character_ids: list[int] = Field(default_factory=list)
    location_id: int | None = None


class SessionTransitionIn(BaseModel):
    location_id: int
    character_ids: list[int] = Field(default_factory=list)
    note: str = ""
    extract: bool = True


class ParticipantIn(BaseModel):
    character_id: int


class ChatIn(BaseModel):
    session_id: int
    role: str = "user"
    content: str = Field(min_length=1)
    advance_minutes: int | None = Field(default=None, ge=0, le=24 * 60 * 30)


class MessageEditIn(BaseModel):
    content: str = Field(min_length=1)


class LocationIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    parent_id: int | None = None
    description: str = ""


class LocationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    parent_id: int | None = None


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
    start_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class AdvanceIn(BaseModel):
    minutes: int = Field(gt=0, le=24 * 60 * 30)


class SkipIn(BaseModel):
    session_id: int
    minutes: int = Field(gt=0, le=24 * 60 * 30)


class SkipGlobalIn(BaseModel):
    minutes: int = Field(gt=0, le=24 * 60 * 30)
    session_id: int | None = None


class MutateIn(BaseModel):
    instruction: str = Field(min_length=1, max_length=2000)
    session_id: int | None = None


class WorldIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


AVATAR_MAX_BYTES = 5 * 1024 * 1024
AVATAR_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"RIFF", "image/webp"),
)


def detect_image_mime(data: bytes) -> str | None:
    for signature, mime in AVATAR_SIGNATURES:
        if data.startswith(signature):
            return mime
    return None


class WorldOpenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class WorldRulesIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    content: str = Field(max_length=20000)


def create_app(config: Config, llm: LLMClient | None = None) -> FastAPI:
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    app = FastAPI(title="TownEngine")
    worlds_dir = config.base_dir / "data" / "worlds"
    worlds_file = config.base_dir / "data" / "worlds.json"
    registry = bootstrap(config.base_dir, worlds_file, config.db_path)
    conn = None
    clock = None

    def open_world_file(path: Path, name: str) -> None:
        nonlocal conn, clock
        conn = connect(path)
        init_world_state(conn, config.world_start_time)
        if conn.execute("SELECT 1 FROM world_rules WHERE id = 1").fetchone() is None:
            try:
                legacy = config.world_rules_file.read_text(encoding="utf-8")
            except FileNotFoundError:
                legacy = ""
            conn.execute("INSERT INTO world_rules (id, content) VALUES (1, ?)", (legacy,))
            conn.commit()
        clock = Clock(conn)
        app.state.conn = conn
        app.state.clock = clock
        app.state.world_name = name

    open_world_file(config.base_dir / registry["worlds"][registry["current"]], registry["current"])
    app.state.config = config
    app.state.llm = llm or LLMClient(
        config.llm_url,
        config.llm_model,
        samplers={
            "temperature": config.llm_temperature,
            "top_p": config.llm_top_p,
            "top_k": config.llm_top_k,
            "min_p": config.llm_min_p,
            "rep_pen": config.llm_repeat_penalty,
            "rep_pen_range": config.llm_repeat_range,
            "dry_base": config.llm_dry_base,
            "dry_multiplier": config.llm_dry_multiplier,
            "dry_penalty_last_n": config.llm_dry_range,
        },
        thinking=config.llm_thinking_world,
        thinking_max_tokens=config.llm_thinking_max_tokens,
    )
    app.state.kev = KevController(config.kev_url, config.kev_model, provider=config.kev_provider)

    async def run_kev_analysis(message_id: int, session_id: int) -> dict:
        state = build_state(conn, session_id, up_to_id=message_id)
        data = await app.state.kev.analyze(state)
        now = clock.now().isoformat(timespec="minutes")
        conn.execute(
            "INSERT OR REPLACE INTO kev_results "
            "(message_id, session_id, state_text, response_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (message_id, session_id, state, json.dumps(data), now),
        )
        conn.commit()
        return data

    def world_rules() -> str:
        row = conn.execute("SELECT content FROM world_rules WHERE id = 1").fetchone()
        return row["content"] if row else ""

    @app.get("/api/state")
    async def state():
        characters = conn.execute(
            "SELECT c.id, c.name, c.description, c.personality, c.current_location_id, "
            "c.home_location_id, c.is_user, c.avatar IS NOT NULL AS has_avatar, "
            "l.name AS location_name FROM characters c "
            "LEFT JOIN locations l ON l.id = c.current_location_id ORDER BY c.id"
        ).fetchall()
        character_dicts = []
        for row in characters:
            entry = dict(row)
            entry["has_avatar"] = bool(entry["has_avatar"])
            character_dicts.append(entry)
        return {
            "world_time": clock.now().isoformat(timespec="minutes"),
            "world": app.state.world_name,
            "characters": character_dicts,
            "llm_url": config.llm_url,
        }

    @app.post("/api/characters")
    async def create_character(payload: CharacterIn):
        if payload.location_id is not None:
            check_location(payload.location_id)
        if payload.home_location_id is not None:
            check_location(payload.home_location_id)
        cursor = conn.execute(
            "INSERT INTO characters (name, description, personality, current_location_id, home_location_id, is_user) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                payload.name,
                payload.description,
                payload.personality,
                payload.location_id,
                payload.home_location_id,
                1 if payload.is_user else 0,
            ),
        )
        if payload.is_user:
            conn.execute("UPDATE characters SET is_user = 0 WHERE id != ?", (cursor.lastrowid,))
        if payload.location_id is not None:
            conn.execute(
                "INSERT INTO location_history (character_id, location_id, start_time) VALUES (?, ?, ?)",
                (cursor.lastrowid, payload.location_id, clock.now().isoformat(timespec="minutes")),
            )
        conn.commit()
        return {"id": cursor.lastrowid}

    @app.get("/api/characters/{character_id}/avatar")
    async def get_avatar(character_id: int):
        row = conn.execute(
            "SELECT avatar, avatar_mime FROM characters WHERE id = ?", (character_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Personnage inconnu")
        if row["avatar"] is None:
            raise HTTPException(404, "Pas d'image")
        mime = row["avatar_mime"] or "image/png"
        return Response(content=row["avatar"], media_type=mime)

    @app.post("/api/characters/{character_id}/avatar")
    async def set_avatar(character_id: int, request: Request):
        if get_character(conn, character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        data = await request.body()
        if not data:
            raise HTTPException(400, "Fichier vide")
        if len(data) > AVATAR_MAX_BYTES:
            raise HTTPException(413, "Image trop volumineuse (5 Mo max)")
        mime = detect_image_mime(data)
        if mime is None:
            raise HTTPException(400, "Format non support\u00e9 : PNG attendu")
        conn.execute(
            "UPDATE characters SET avatar = ?, avatar_mime = ? WHERE id = ?",
            (data, mime, character_id),
        )
        conn.commit()
        return {"ok": True}

    @app.delete("/api/characters/{character_id}/avatar")
    async def delete_avatar(character_id: int):
        if get_character(conn, character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        conn.execute(
            "UPDATE characters SET avatar = NULL, avatar_mime = NULL WHERE id = ?",
            (character_id,),
        )
        conn.commit()
        return {"ok": True}

    @app.patch("/api/characters/{character_id}")
    async def update_character(character_id: int, payload: CharacterUpdate):
        if get_character(conn, character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        if payload.home_location_id is not None:
            check_location(payload.home_location_id)
        updates = {
            "name": payload.name,
            "description": payload.description,
            "personality": payload.personality,
            "home_location_id": payload.home_location_id,
        }
        for column, value in updates.items():
            if value is not None:
                conn.execute(f"UPDATE characters SET {column} = ? WHERE id = ?", (value, character_id))
        if payload.is_user is not None:
            if payload.is_user:
                conn.execute("UPDATE characters SET is_user = 0 WHERE id != ?", (character_id,))
            conn.execute(
                "UPDATE characters SET is_user = ? WHERE id = ?",
                (1 if payload.is_user else 0, character_id),
            )
        conn.commit()
        return {"ok": True}

    @app.post("/api/characters/{character_id}/move")
    async def move_character(character_id: int, payload: CharacterMoveIn):
        character = get_character(conn, character_id)
        if character is None:
            raise HTTPException(404, "Personnage inconnu")
        check_location(payload.location_id)
        if character["current_location_id"] == payload.location_id:
            raise HTTPException(400, "Le personnage est déjà à cet endroit")
        location = conn.execute(
            "SELECT name FROM locations WHERE id = ?", (payload.location_id,)
        ).fetchone()
        now = clock.now().isoformat(timespec="minutes")
        characters = {
            row["name"].lower(): row["id"]
            for row in conn.execute("SELECT id, name FROM characters").fetchall()
        }
        locations = {
            row["name"].lower(): row["id"]
            for row in conn.execute("SELECT id, name FROM locations").fetchall()
        }
        ok, info = apply_mutation(
            conn,
            {
                "kind": "location_move",
                "character": character["name"],
                "location": location["name"],
                "note": payload.reason,
            },
            characters,
            locations,
            now,
            None,
            None,
            config.llm_model,
        )
        if not ok:
            raise HTTPException(400, info)
        conn.commit()
        return {"ok": True, "summary": info}

    @app.get("/api/characters/{character_id}/traits")
    async def list_traits(character_id: int):
        if get_character(conn, character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        rows = conn.execute(
            "SELECT id, text AS trait, kind, start_time FROM facts "
            "WHERE character_id = ? AND end_time IS NULL ORDER BY id",
            (character_id,),
        ).fetchall()
        return [
            {"id": row["id"], "trait": row["trait"], "kind": row["kind"], "start_time": row["start_time"]}
            for row in rows
        ]

    @app.post("/api/characters/{character_id}/traits")
    async def create_trait(character_id: int, payload: TraitIn):
        if get_character(conn, character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        now = clock.now().isoformat(timespec="minutes")
        fact_id = add_fact(
            conn,
            payload.trait.strip(),
            now,
            kind=payload.kind.strip() or "state",
            character_id=character_id,
        )
        conn.commit()
        return {"id": fact_id, "ok": True}

    @app.put("/api/traits/{trait_id}")
    async def update_trait(trait_id: int, payload: TraitIn):
        if not edit_fact(conn, trait_id, payload.trait.strip(), payload.kind.strip() or "state"):
            raise HTTPException(404, "Note inconnue")
        conn.commit()
        return {"ok": True}

    @app.delete("/api/traits/{trait_id}")
    async def delete_trait(trait_id: int):
        if not close_fact(conn, trait_id, clock.now().isoformat(timespec="minutes")):
            raise HTTPException(404, "Note inconnue")
        conn.commit()
        return {"ok": True}

    @app.get("/api/characters/{character_id}/history")
    async def character_history(character_id: int):
        if get_character(conn, character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        entries: list[dict] = []
        for row in conn.execute(
            "SELECT id, start_time AS timestamp_world, end_time AS time_end, kind, character_ids, "
            "text AS summary, importance FROM facts "
            "WHERE superseded_by IS NULL ORDER BY start_time DESC LIMIT 200"
        ).fetchall():
            ids = {int(x) for x in (row["character_ids"] or "").split(",") if x.strip().isdigit()}
            if character_id in ids:
                entries.append(
                    {"type": "event", "kind": row["kind"], "timestamp_world": row["timestamp_world"],
                     "time_end": row["time_end"], "summary": row["summary"], "importance": row["importance"]}
                )
        for row in conn.execute(
            "SELECT id, timestamp_world, time_end, character_ids, summary, importance FROM interactions "
            "WHERE superseded_by IS NULL ORDER BY timestamp_world DESC LIMIT 200"
        ).fetchall():
            ids = {int(x) for x in (row["character_ids"] or "").split(",") if x.strip().isdigit()}
            if character_id in ids:
                entries.append(
                    {"type": "interaction", "kind": "interaction", "timestamp_world": row["timestamp_world"],
                     "time_end": row["time_end"], "summary": row["summary"], "importance": row["importance"]}
                )
        for row in conn.execute(
            "SELECT h.id, h.start_time, h.end_time, h.note, l.name AS location_name "
            "FROM location_history h JOIN locations l ON l.id = h.location_id "
            "WHERE h.character_id = ? ORDER BY h.start_time DESC LIMIT 100",
            (character_id,),
        ).fetchall():
            summary = f"{row['location_name']}" + (f" — {row['note']}" if row["note"] else "")
            entries.append(
                {"type": "move", "kind": "move", "timestamp_world": row["start_time"],
                 "time_end": row["end_time"], "summary": summary, "importance": 1}
            )
        entries.sort(key=lambda e: e["timestamp_world"], reverse=True)
        return entries[:200]

    @app.delete("/api/characters/{character_id}")
    async def delete_character(character_id: int):
        if get_character(conn, character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        if conn.execute("SELECT 1 FROM messages WHERE character_id = ?", (character_id,)).fetchone():
            raise HTTPException(400, "Ce personnage a des messages enregistrés")
        if conn.execute(
            "SELECT 1 FROM session_characters WHERE character_id = ?", (character_id,)
        ).fetchone() or conn.execute(
            "SELECT 1 FROM sessions WHERE character_id = ?", (character_id,)
        ).fetchone():
            raise HTTPException(400, "Ce personnage participe à une session")
        for row in conn.execute(
            "SELECT character_id, character_ids FROM facts WHERE character_ids != '' OR character_id IS NOT NULL"
        ).fetchall():
            ids = {int(x) for x in (row["character_ids"] or "").split(",") if x.strip().isdigit()}
            if character_id in ids or row["character_id"] == character_id:
                raise HTTPException(400, "Ce personnage apparaît dans le journal du monde")
        for row in conn.execute("SELECT character_ids FROM interactions").fetchall():
            ids = {int(x) for x in (row["character_ids"] or "").split(",") if x.strip().isdigit()}
            if character_id in ids:
                raise HTTPException(400, "Ce personnage apparaît dans le journal du monde")
        conn.execute("DELETE FROM schedule_overrides WHERE character_id = ?", (character_id,))
        conn.execute("DELETE FROM schedules WHERE character_id = ?", (character_id,))
        conn.execute("DELETE FROM facts WHERE character_id = ?", (character_id,))
        conn.execute("DELETE FROM location_history WHERE character_id = ?", (character_id,))
        conn.execute(
            "DELETE FROM relations WHERE character_a = ? OR character_b = ?",
            (character_id, character_id),
        )
        conn.execute("DELETE FROM characters WHERE id = ?", (character_id,))
        conn.commit()
        return {"ok": True}

    @app.post("/api/characters/generate")
    async def generate_character(payload: CharacterGenIn):
        now = clock.now().isoformat(timespec="minutes")

        async def call_llm(messages: list[dict], max_tokens: int = 1024) -> str:
            collected: list[str] = []
            try:
                async for delta in app.state.llm.stream_chat(messages, max_tokens=max_tokens):
                    collected.append(delta)
            except LLMError as exc:
                raise HTTPException(502, f"LLM injoignable : {exc}")
            return "".join(collected)

        notes = parse_notes(
            await call_llm(build_research_messages(conn, payload.instruction, now), max_tokens=3072)
        )
        proposal = parse_design(
            await call_llm(build_designer_messages(conn, payload.instruction, notes), max_tokens=3072)
        )
        if proposal is None:
            raise HTTPException(502, "Réponse du LLM illisible")
        created, error = apply_design(conn, proposal, now, config.llm_model)
        if error:
            conn.commit()
            raise HTTPException(502, f"Création refusée : {error}")
        conn.commit()
        return created

    @app.post("/api/characters/{character_id}/adapt")
    async def adapt_character(character_id: int, payload: CharacterAdaptIn):
        character = get_character(conn, character_id)
        if character is None:
            raise HTTPException(404, "Personnage inconnu")
        now = clock.now().isoformat(timespec="minutes")

        async def call_llm(messages: list[dict], max_tokens: int = 1024) -> str:
            collected: list[str] = []
            try:
                async for delta in app.state.llm.stream_chat(messages, max_tokens=max_tokens):
                    collected.append(delta)
            except LLMError as exc:
                raise HTTPException(502, f"LLM injoignable : {exc}")
            return "".join(collected)

        notes = parse_notes(
            await call_llm(build_research_messages(conn, payload.instruction, now), max_tokens=3072)
        )
        proposal = parse_design(
            await call_llm(
                build_adapter_messages(conn, character, payload.instruction, notes), max_tokens=3072
            )
        )
        if proposal is None:
            raise HTTPException(502, "Réponse du LLM illisible")
        result, error = apply_adaptation(conn, character_id, proposal, now, config.llm_model)
        if error:
            conn.commit()
            raise HTTPException(502, f"Adaptation refusée : {error}")
        conn.commit()
        return result

    @app.post("/api/sessions")
    async def create_session(payload: SessionIn):
        ids: list[int] = []
        for cid in [*payload.character_ids, payload.character_id]:
            if cid is not None and cid not in ids:
                ids.append(cid)
        if not ids:
            raise HTTPException(400, "Au moins un personnage est requis")
        for cid in ids:
            if get_character(conn, cid) is None:
                raise HTTPException(404, "Personnage inconnu")
        if payload.location_id is not None:
            check_location(payload.location_id)
        cursor = conn.execute(
            "INSERT INTO sessions (character_id, location_id) VALUES (?, ?)",
            (ids[0], payload.location_id),
        )
        session_id = cursor.lastrowid
        for position, cid in enumerate(ids):
            conn.execute(
                "INSERT INTO session_characters (session_id, character_id, position) VALUES (?, ?, ?)",
                (session_id, cid, position),
            )
        conn.commit()
        return {"id": session_id}

    @app.post("/api/sessions/{session_id}/transition")
    async def transition_session(session_id: int, payload: SessionTransitionIn):
        session = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if session is None:
            raise HTTPException(404, "Session inconnue")
        check_location(payload.location_id)
        ids: list[int] = []
        for cid in payload.character_ids:
            if cid not in ids:
                ids.append(cid)
        if not ids:
            raise HTTPException(400, "Au moins un personnage est requis")
        for cid in ids:
            if get_character(conn, cid) is None:
                raise HTTPException(404, "Personnage inconnu")
        now = clock.now().isoformat(timespec="minutes")
        extraction = None
        if payload.extract:
            try:
                extraction = await librarian_extract(conn, app.state.llm, session_id, config.llm_model)
            except LLMError as exc:
                raise HTTPException(502, f"LLM injoignable : {exc}")
        characters = {
            row["name"].lower(): row["id"]
            for row in conn.execute("SELECT id, name FROM characters").fetchall()
        }
        locations = {
            row["name"].lower(): row["id"]
            for row in conn.execute("SELECT id, name FROM locations").fetchall()
        }
        destination = conn.execute(
            "SELECT name FROM locations WHERE id = ?", (payload.location_id,)
        ).fetchone()["name"]
        moved: list[str] = []
        rejected: list[str] = []
        for cid in ids:
            character = conn.execute(
                "SELECT name, current_location_id FROM characters WHERE id = ?", (cid,)
            ).fetchone()
            if character["current_location_id"] == payload.location_id:
                continue
            ok, info = apply_mutation(
                conn,
                {
                    "kind": "location_move",
                    "character": character["name"],
                    "location": destination,
                    "note": payload.note,
                },
                characters,
                locations,
                now,
                None,
                None,
                config.llm_model,
            )
            if ok:
                moved.append(info)
            else:
                rejected.append(f"{character['name']} : {info}")
                record_rejected(conn, {"kind": "location_move"}, now, info, None, None, config.llm_model)
        cursor = conn.execute(
            "INSERT INTO sessions (character_id, location_id) VALUES (?, ?)",
            (ids[0], payload.location_id),
        )
        new_session_id = cursor.lastrowid
        for position, cid in enumerate(ids):
            conn.execute(
                "INSERT INTO session_characters (session_id, character_id, position) VALUES (?, ?, ?)",
                (new_session_id, cid, position),
            )
        conn.commit()
        return {"id": new_session_id, "moved": moved, "rejected": rejected, "extraction": extraction}

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: int):
        session = conn.execute(
            "SELECT s.id, s.character_id, s.location_id, l.name AS location_name "
            "FROM sessions s LEFT JOIN locations l ON l.id = s.location_id "
            "WHERE s.id = ?",
            (session_id,),
        ).fetchone()
        if session is None:
            raise HTTPException(404, "Session inconnue")
        return dict(session)

    @app.get("/api/sessions/{session_id}/characters")
    async def list_participants(session_id: int):
        if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
            raise HTTPException(404, "Session inconnue")
        rows = conn.execute(
            "SELECT c.id, c.name, c.is_user FROM session_characters sc "
            "JOIN characters c ON c.id = sc.character_id "
            "WHERE sc.session_id = ? ORDER BY sc.position, c.id",
            (session_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    @app.post("/api/sessions/{session_id}/characters")
    async def add_participant(session_id: int, payload: ParticipantIn):
        if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
            raise HTTPException(404, "Session inconnue")
        if get_character(conn, payload.character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        already = conn.execute(
            "SELECT 1 FROM session_characters WHERE session_id = ? AND character_id = ?",
            (session_id, payload.character_id),
        ).fetchone()
        if already is None:
            position = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM session_characters WHERE session_id = ?",
                (session_id,),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO session_characters (session_id, character_id, position) VALUES (?, ?, ?)",
                (session_id, payload.character_id, position),
            )
            conn.commit()
        return {"ok": True}

    @app.delete("/api/sessions/{session_id}/characters/{character_id}")
    async def remove_participant(session_id: int, character_id: int):
        if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
            raise HTTPException(404, "Session inconnue")
        conn.execute(
            "DELETE FROM session_characters WHERE session_id = ? AND character_id = ?",
            (session_id, character_id),
        )
        conn.commit()
        return {"ok": True}

    @app.get("/api/sessions/{session_id}/messages")
    async def list_messages(session_id: int):
        if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
            raise HTTPException(404, "Session inconnue")
        rows = conn.execute(
            "SELECT m.id, m.timestamp_world, m.role, m.content, c.id AS char_id, c.name AS char_name "
            "FROM messages m LEFT JOIN characters c ON c.id = m.character_id "
            "WHERE m.session_id = ? ORDER BY m.id",
            (session_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    @app.put("/api/messages/{message_id}")
    async def edit_message(message_id: int, payload: MessageEditIn):
        if conn.execute("SELECT 1 FROM messages WHERE id = ?", (message_id,)).fetchone() is None:
            raise HTTPException(404, "Message inconnu")
        if not payload.content.strip():
            raise HTTPException(422, "Le contenu ne peut pas être vide")
        conn.execute("UPDATE messages SET content = ? WHERE id = ?", (payload.content, message_id))
        conn.commit()
        return {"ok": True}

    @app.delete("/api/messages/{message_id}")
    async def delete_message(message_id: int):
        if conn.execute("SELECT 1 FROM messages WHERE id = ?", (message_id,)).fetchone() is None:
            raise HTTPException(404, "Message inconnu")
        conn.execute("DELETE FROM messages WHERE id = ?", (message_id,))
        conn.commit()
        return {"ok": True}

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
        if "parent_id" in payload.model_fields_set:
            if payload.parent_id is not None:
                if payload.parent_id == location_id:
                    raise HTTPException(400, "Un lieu ne peut pas être son propre parent")
                check_location(payload.parent_id)
                parent = payload.parent_id
                seen = {location_id}
                while parent is not None:
                    if parent in seen:
                        raise HTTPException(400, "Ce déplacement créerait une boucle de lieux")
                    seen.add(parent)
                    row = conn.execute("SELECT parent_id FROM locations WHERE id = ?", (parent,)).fetchone()
                    parent = row["parent_id"] if row else None
            conn.execute(
                "UPDATE locations SET parent_id = ? WHERE id = ?", (payload.parent_id, location_id)
            )
        conn.commit()
        return {"ok": True}

    @app.delete("/api/locations/{location_id}")
    async def delete_location(location_id: int):
        if conn.execute("SELECT 1 FROM locations WHERE id = ?", (location_id,)).fetchone() is None:
            raise HTTPException(404, "Lieu inconnu")
        if conn.execute("SELECT 1 FROM locations WHERE parent_id = ?", (location_id,)).fetchone():
            raise HTTPException(400, "Des sous-lieux dépendent de ce lieu")
        if conn.execute(
            "SELECT 1 FROM characters WHERE current_location_id = ? OR home_location_id = ?",
            (location_id, location_id),
        ).fetchone():
            raise HTTPException(400, "Des personnages se trouvent ou habitent ici")
        if conn.execute("SELECT 1 FROM schedules WHERE location_id = ?", (location_id,)).fetchone():
            raise HTTPException(400, "Des emplois du temps utilisent ce lieu")
        if conn.execute("SELECT 1 FROM schedule_overrides WHERE location_id = ?", (location_id,)).fetchone():
            raise HTTPException(400, "Des exceptions d'emploi du temps utilisent ce lieu")
        if conn.execute("SELECT 1 FROM sessions WHERE location_id = ?", (location_id,)).fetchone():
            raise HTTPException(400, "Des sessions se déroulent ici")
        if conn.execute("SELECT 1 FROM location_history WHERE location_id = ?", (location_id,)).fetchone():
            raise HTTPException(400, "Ce lieu apparaît dans l'historique des déplacements")
        if conn.execute("SELECT 1 FROM facts WHERE location_id = ?", (location_id,)).fetchone():
            raise HTTPException(400, "Ce lieu apparaît dans le journal du monde")
        if conn.execute("SELECT 1 FROM interactions WHERE location_id = ?", (location_id,)).fetchone():
            raise HTTPException(400, "Ce lieu apparaît dans les interactions enregistrées")
        conn.execute("DELETE FROM locations WHERE id = ?", (location_id,))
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

    @app.put("/api/schedules/{schedule_id}")
    async def update_schedule(schedule_id: int, payload: ScheduleIn):
        if conn.execute("SELECT 1 FROM schedules WHERE id = ?", (schedule_id,)).fetchone() is None:
            raise HTTPException(404, "Règle inconnue")
        check_location(payload.location_id)
        conn.execute(
            "UPDATE schedules SET days = ?, start_time = ?, end_time = ?, location_id = ?, activity = ? "
            "WHERE id = ?",
            (payload.days, payload.start_time, payload.end_time, payload.location_id, payload.activity, schedule_id),
        )
        conn.commit()
        return {"ok": True}

    @app.delete("/api/schedules/{schedule_id}")
    async def delete_schedule(schedule_id: int):
        conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
        conn.commit()
        return {"ok": True}

    @app.get("/api/characters/{character_id}/relations")
    async def list_relations(character_id: int):
        if get_character(conn, character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        rows = conn.execute(
            "SELECT c.id AS character_id, c.name, r.status, r.note FROM relations r "
            "JOIN characters c ON c.id = CASE WHEN r.character_a = ? THEN r.character_b ELSE r.character_a END "
            "WHERE (r.character_a = ? OR r.character_b = ?) AND r.end_time IS NULL ORDER BY c.name",
            (character_id, character_id, character_id),
        ).fetchall()
        return [dict(row) for row in rows]

    @app.post("/api/characters/{character_id}/overrides")
    async def create_override(character_id: int, payload: OverrideIn):
        if get_character(conn, character_id) is None:
            raise HTTPException(404, "Personnage inconnu")
        if (payload.start_time is None) != (payload.end_time is None):
            raise HTTPException(422, "start_time et end_time doivent être fournis ensemble")
        check_location(payload.location_id)
        cursor = conn.execute(
            "INSERT INTO schedule_overrides (character_id, date_start, date_end, location_id, activity, reason, start_time, end_time) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                character_id,
                payload.date_start,
                payload.date_end,
                payload.location_id,
                payload.activity,
                payload.reason,
                payload.start_time,
                payload.end_time,
            ),
        )
        conn.commit()
        return {"id": cursor.lastrowid}

    @app.put("/api/overrides/{override_id}")
    async def update_override(override_id: int, payload: OverrideIn):
        row = conn.execute(
            "SELECT * FROM schedule_overrides WHERE id = ?", (override_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Exception inconnue")
        if payload.date_end < payload.date_start:
            raise HTTPException(422, "date_end avant date_start")
        if (payload.start_time is None) != (payload.end_time is None):
            raise HTTPException(422, "start_time et end_time doivent être fournis ensemble")
        if payload.location_id is not None:
            check_location(payload.location_id)
        conn.execute(
            "UPDATE schedule_overrides SET date_start = ?, date_end = ?, location_id = ?, activity = ?, "
            "reason = ?, start_time = ?, end_time = ? WHERE id = ?",
            (
                payload.date_start,
                payload.date_end,
                payload.location_id,
                payload.activity,
                payload.reason,
                payload.start_time,
                payload.end_time,
                override_id,
            ),
        )
        conn.commit()
        return {"ok": True}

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
            "SELECT id, start_time AS timestamp_world, end_time AS time_end, kind, character_ids, "
            "location_id, text AS summary, importance, superseded_by FROM facts "
            "WHERE superseded_by IS NULL ORDER BY start_time DESC, id DESC LIMIT ?",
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

    @app.post("/api/sessions/{session_id}/extract/propose")
    async def propose_extraction(session_id: int):
        session = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if session is None:
            raise HTTPException(404, "Session inconnue")
        try:
            proposals = await librarian_propose(conn, app.state.llm, session_id, config.llm_model)
        except LLMError as exc:
            logger.warning("Extraction : %s", exc)
            raise HTTPException(502, f"LLM injoignable : {exc}")
        except Exception as exc:
            logger.exception("Extraction : erreur inattendue (session %s)", session_id)
            raise HTTPException(502, f"Extraction impossible : {exc}")
        return proposals

    @app.post("/api/sessions/{session_id}/extract/apply")
    async def apply_extraction(session_id: int, proposals: dict):
        session = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if session is None:
            raise HTTPException(404, "Session inconnue")
        proposals["session_id"] = session_id
        return librarian_apply(conn, proposals)

    @app.get("/api/sessions/{session_id}/debug/prompt")
    async def debug_prompt(session_id: int):
        participants, persona, responders, scene_location = _scene_setup(session_id)
        prompts = [
            {
                "character": responder["name"],
                "character_id": responder["id"],
                "system_prompt": build_responder_prompt(
                    responder, session_id, participants, persona, scene_location
                ),
            }
            for responder in responders
        ]
        return {
            "session_id": session_id,
            "world_time": clock.now().isoformat(timespec="minutes"),
            "prompts": prompts,
        }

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
            proposals = None
            try:
                proposals = await librarian_propose(
                    conn, app.state.llm, payload.session_id, config.llm_model
                )
            except Exception as exc:
                logger.exception("Extraction (saut local) échouée")
                yield sse({"type": "status", "text": f"⚠️ Extraction impossible : {exc}"})
            yield sse({"type": "status", "text": "Simulation des déplacements…"})
            moves = advance_world(conn, t0, t1)
            clock.set(t1)
            skip_messages = build_skip_messages(conn, moves, t0, t1)
            try:
                async for delta in app.state.llm.stream_chat(skip_messages):
                    collected.append(delta)
                    yield sse({"type": "delta", "text": delta})
            except Exception as exc:
                logger.warning("LLM indisponible pendant le saut : %s", exc)
                note = f"{exc}" if isinstance(exc, LLMError) else "erreur inattendue du LLM"
                collected = [f"(simulation déterministe, LLM indisponible : {note}) "]
            content = "".join(collected).strip() or fallback_summary(conn, moves)
            hours, minutes = divmod(payload.minutes, 60)
            label = f"Saut de {hours} h {minutes:02d} ({iso_minutes(t0)} → {iso_minutes(t1)}) : {content}"
            conn.execute(
                "INSERT INTO messages (session_id, timestamp_world, role, content) VALUES (?, ?, 'narrator', ?)",
                (payload.session_id, iso_minutes(t1), label),
            )
            add_fact(
                conn,
                content,
                iso_minutes(t0),
                kind="skip",
                character_ids=str(session["character_id"]),
                end_time=iso_minutes(t1),
            )
            conn.commit()
            yield sse(
                {
                    "type": "done",
                    "message": {"timestamp_world": iso_minutes(t1), "role": "narrator", "content": label},
                    "world_time": iso_minutes(t1),
                    "proposals": [proposals] if proposals else [],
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
            all_proposals: list[dict] = []
            extraction_failures = 0
            for session in conn.execute("SELECT id FROM sessions").fetchall():
                try:
                    proposals = await librarian_propose(
                        conn, app.state.llm, session["id"], config.llm_model
                    )
                    if proposals["processed"]:
                        all_proposals.append(proposals)
                except Exception:
                    extraction_failures += 1
                    logger.exception("Extraction (saut global) échouée pour la session %s", session["id"])
            if extraction_failures:
                yield sse(
                    {
                        "type": "status",
                        "text": f"⚠️ Extraction impossible pour {extraction_failures} session(s) : voir les logs",
                    }
                )
            yield sse({"type": "status", "text": "Simulation des déplacements du monde…"})
            moves = advance_world(conn, t0, t1)
            clock.set(t1)
            meetings = find_copresence(moves)
            if meetings:
                yield sse({"type": "status", "text": "Tri des co-présences notables…"})
                triage_out: list[str] = []
                try:
                    async for delta in app.state.llm.stream_chat(
                        build_triage_messages(conn, meetings, t0, t1)
                    ):
                        triage_out.append(delta)
                except Exception as exc:
                    logger.warning("Tri des co-présences indisponible : %s", exc)
                meetings = parse_triage_reply("".join(triage_out), meetings)
            global_messages = build_global_messages(conn, moves, meetings, t0, t1)
            yield sse({"type": "status", "text": "Simulation du monde en cours…"})
            try:
                async for delta in app.state.llm.stream_chat(global_messages, max_tokens=3072):
                    collected.append(delta)
            except Exception as exc:
                logger.warning("LLM indisponible pendant le saut : %s", exc)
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
            add_fact(
                conn,
                resume,
                iso_minutes(t0),
                kind="skip_global",
                end_time=iso_minutes(t1),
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
                    "proposals": all_proposals,
                }
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    def _scene_setup(session_id: int):
        session = conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if session is None:
            raise HTTPException(404, "Session inconnue")
        participants = session_participants(conn, session_id)
        if not participants:
            raise HTTPException(404, "Personnage inconnu")
        persona = next((p for p in participants if p["is_user"]), None)
        responders = [p for p in participants if not p["is_user"]]
        if not responders:
            raise HTTPException(400, "Aucun personnage à incarner dans cette session")
        scene_location = (
            location_path(conn, session["location_id"])
            if session["location_id"] is not None
            else None
        )
        return participants, persona, responders, scene_location

    def build_responder_prompt(
        responder: sqlite3.Row,
        session_id: int,
        participants: list,
        persona: sqlite3.Row | None,
        scene_location: str | None,
    ) -> str:
        variation_notice = None
        if config.variation_enabled:
            recent = conn.execute(
                "SELECT content FROM messages WHERE session_id = ? AND character_id = ? "
                "AND role = 'assistant' ORDER BY id DESC LIMIT 3",
                (session_id, responder["id"]),
            ).fetchall()
            variation_notice = build_variation_notice(
                [row["content"] for row in reversed(recent)]
            )
        kev_guide = None
        if config.kev_guide:
            row = conn.execute(
                "SELECT kr.response_json FROM kev_results kr "
                "JOIN messages m ON m.id = kr.message_id "
                "WHERE kr.session_id = ? AND m.role IN ('user', 'narrator') "
                "ORDER BY m.id DESC LIMIT 1",
                (session_id,),
            ).fetchone()
            if row:
                try:
                    kev_guide = guidance_text(parse_guidance(json.loads(row["response_json"])))
                except (ValueError, KeyError, TypeError):
                    kev_guide = None
        return build_system_prompt(
            conn,
            responder,
            clock.now(),
            world_rules(),
            session_id=session_id,
            scene=participants,
            persona=persona,
            scene_location=scene_location,
            max_reply_chars=config.max_reply_chars,
            variation_notice=variation_notice,
            kev_guide=kev_guide,
        )

    async def respond_stream(
        session_id: int,
        participants: list,
        persona: sqlite3.Row | None,
        responders: list,
        scene_location: str | None,
        saved: list[dict],
    ):
        participant_names = [p["name"] for p in participants]
        for responder in responders:
            system_prompt = build_responder_prompt(
                responder, session_id, participants, persona, scene_location
            )
            llm_messages = build_llm_messages(
                conn,
                session_id,
                system_prompt,
                config.recent_budget_tokens,
                config.chars_per_token,
                speaker=responder["name"] if len(responders) > 1 else None,
                max_context_tokens=config.max_context_tokens,
            )
            yield {
                "type": "char_start",
                "character": responder["name"],
                "character_id": responder["id"],
            }
            collected: list[str] = []
            reply_tokens = max(64, config.max_reply_chars // config.chars_per_token + 96)
            try:
                async for delta in app.state.llm.stream_chat(
                    llm_messages, max_tokens=reply_tokens, thinking=config.llm_thinking_scene
                ):
                    collected.append(delta)
                    yield {"type": "delta", "character": responder["name"], "text": delta}
            except LLMError as exc:
                yield {"type": "error", "character": responder["name"], "message": str(exc)}
                continue
            content = strip_speaker_prefix("".join(collected), participant_names)
            cursor = conn.execute(
                "INSERT INTO messages (session_id, timestamp_world, role, content, character_id) "
                "VALUES (?, ?, 'assistant', ?, ?)",
                (
                    session_id,
                    clock.now().isoformat(timespec="minutes"),
                    content,
                    responder["id"],
                ),
            )
            conn.commit()
            saved.append(
                {
                    "id": cursor.lastrowid,
                    "timestamp_world": clock.now().isoformat(timespec="minutes"),
                    "role": "assistant",
                    "content": content,
                    "char_id": responder["id"],
                    "char_name": responder["name"],
                }
            )
            try:
                await run_kev_analysis(cursor.lastrowid, session_id)
            except Exception:
                logger.exception("Analyse Kev échouée (message %s)", cursor.lastrowid)

    @app.get("/api/messages/{message_id}/kev")
    def get_kev_result(message_id: int):
        row = conn.execute(
            "SELECT * FROM kev_results WHERE message_id = ?", (message_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Ce message n'a pas encore été analysé")
        data = json.loads(row["response_json"])
        return {
            "message_id": message_id,
            "state": row["state_text"],
            "normalized": parse_guidance(data),
            "result": data,
            "created_at": row["created_at"],
        }

    @app.post("/api/messages/{message_id}/kev")
    async def analyze_message_kev(message_id: int):
        msg = conn.execute(
            "SELECT session_id FROM messages WHERE id = ?", (message_id,)
        ).fetchone()
        if msg is None:
            raise HTTPException(404, "Message inconnu")
        try:
            data = await run_kev_analysis(message_id, msg["session_id"])
        except KevError as exc:
            raise HTTPException(502, f"Kev injoignable : {exc}")
        return {
            "message_id": message_id,
            "normalized": parse_guidance(data),
            "result": data,
        }

    @app.post("/api/chat")
    async def chat(payload: ChatIn):
        if payload.role not in ("user", "narrator"):
            raise HTTPException(400, "role doit être 'user' ou 'narrator'")
        participants, persona, responders, scene_location = _scene_setup(payload.session_id)

        now = clock.now()
        author_id = persona["id"] if payload.role == "user" and persona is not None else None
        cursor = conn.execute(
            "INSERT INTO messages (session_id, timestamp_world, role, content, character_id) VALUES (?, ?, ?, ?, ?)",
            (payload.session_id, now.isoformat(timespec="minutes"), payload.role, payload.content, author_id),
        )
        conn.commit()
        try:
            await run_kev_analysis(cursor.lastrowid, payload.session_id)
        except Exception:
            logger.exception("Analyse Kev échouée (message %s)", cursor.lastrowid)

        async def event_stream():
            saved: list[dict] = []
            yield sse(
                {
                    "type": "start",
                    "world_time": now.isoformat(timespec="minutes"),
                    "message_id": cursor.lastrowid,
                }
            )
            async for evt in respond_stream(
                payload.session_id, participants, persona, responders, scene_location, saved
            ):
                yield sse(evt)
            if payload.advance_minutes is not None:
                advance_by = payload.advance_minutes
            else:
                advance_by = config.minutes_per_message
            new_time = clock.advance(advance_by)
            yield sse(
                {
                    "type": "done",
                    "messages": saved,
                    "world_time": new_time.isoformat(timespec="minutes"),
                }
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.post("/api/sessions/{session_id}/replay")
    async def replay_session(session_id: int):
        participants, persona, responders, scene_location = _scene_setup(session_id)
        rows = conn.execute(
            "SELECT id, role FROM messages WHERE session_id = ? ORDER BY id DESC",
            (session_id,),
        ).fetchall()
        trailing: list[int] = []
        for row in rows:
            if row["role"] != "assistant":
                break
            trailing.append(row["id"])

        async def event_stream():
            conn.executemany("DELETE FROM messages WHERE id = ?", [(mid,) for mid in trailing])
            conn.commit()
            saved: list[dict] = []
            yield sse({"type": "start", "world_time": clock.now().isoformat(timespec="minutes")})
            async for evt in respond_stream(
                session_id, participants, persona, responders, scene_location, saved
            ):
                yield sse(evt)
            yield sse(
                {
                    "type": "done",
                    "messages": saved,
                    "world_time": clock.now().isoformat(timespec="minutes"),
                }
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.post("/api/mutate")
    async def mutate(payload: MutateIn):
        if payload.session_id is not None and conn.execute(
            "SELECT 1 FROM sessions WHERE id = ?", (payload.session_id,)
        ).fetchone() is None:
            raise HTTPException(404, "Session inconnue")
        now = clock.now().isoformat(timespec="minutes")
        messages = build_mutator_messages(conn, payload.instruction, now)
        collected: list[str] = []
        try:
            async for delta in app.state.llm.stream_chat(messages):
                collected.append(delta)
        except LLMError as exc:
            raise HTTPException(502, f"LLM injoignable : {exc}")
        characters = {
            row["name"].lower(): row["id"]
            for row in conn.execute("SELECT id, name FROM characters").fetchall()
        }
        locations = {
            row["name"].lower(): row["id"]
            for row in conn.execute("SELECT id, name FROM locations").fetchall()
        }
        applied: list[str] = []
        rejected: list[str] = []
        for entry in parse_mutation_list("".join(collected)):
            ok, info = apply_mutation(conn, entry, characters, locations, now, None, None, config.llm_model)
            if ok:
                applied.append(info)
                locations = {
                    row["name"].lower(): row["id"]
                    for row in conn.execute("SELECT id, name FROM locations").fetchall()
                }
            else:
                rejected.append(f"{entry.get('kind')} : {info}")
                record_rejected(conn, entry, now, info, None, None, config.llm_model)
        conn.commit()
        return {"applied": applied, "rejected": rejected}

    @app.get("/api/worlds")
    async def list_worlds():
        reg = load_registry(worlds_file)
        return {"current": reg.get("current"), "worlds": world_entries(config.base_dir, reg)}

    @app.post("/api/worlds")
    async def create_world(payload: WorldIn):
        name = payload.name.strip()
        if not name:
            raise HTTPException(400, "Nom requis")
        reg = load_registry(worlds_file)
        if name in reg["worlds"]:
            raise HTTPException(400, "Un monde porte déjà ce nom")
        path = unique_path(worlds_dir, name)
        open_world_file(path, name)
        reg["worlds"][name] = str(path.relative_to(config.base_dir))
        reg["current"] = name
        save_registry(worlds_file, reg)
        return {"name": name, "world_time": clock.now().isoformat(timespec="minutes")}

    @app.post("/api/worlds/open")
    async def open_world(payload: WorldOpenIn):
        reg = load_registry(worlds_file)
        rel = reg.get("worlds", {}).get(payload.name)
        if rel is None:
            raise HTTPException(404, "Monde inconnu")
        open_world_file(config.base_dir / rel, payload.name)
        reg["current"] = payload.name
        save_registry(worlds_file, reg)
        return {"name": payload.name, "world_time": clock.now().isoformat(timespec="minutes")}

    @app.get("/api/worlds/rules")
    async def get_world_rules(name: str):
        reg = load_registry(worlds_file)
        rel = reg.get("worlds", {}).get(name)
        if rel is None:
            raise HTTPException(404, "Monde inconnu")
        path = config.base_dir / rel
        if not path.exists():
            raise HTTPException(404, "Monde inconnu")
        rules_conn = connect(path)
        row = rules_conn.execute("SELECT content FROM world_rules WHERE id = 1").fetchone()
        rules_conn.close()
        return {"content": row["content"] if row else ""}

    @app.post("/api/worlds/rules")
    async def set_world_rules(payload: WorldRulesIn):
        reg = load_registry(worlds_file)
        rel = reg.get("worlds", {}).get(payload.name)
        if rel is None:
            raise HTTPException(404, "Monde inconnu")
        path = config.base_dir / rel
        rules_conn = connect(path)
        rules_conn.execute(
            "INSERT INTO world_rules (id, content) VALUES (1, ?) "
            "ON CONFLICT(id) DO UPDATE SET content = excluded.content",
            (payload.content,),
        )
        rules_conn.commit()
        rules_conn.close()
        return {"content": payload.content}

    @app.post("/api/worlds/duplicate")
    async def duplicate_world(payload: WorldIn):
        name = payload.name.strip()
        if not name:
            raise HTTPException(400, "Nom requis")
        reg = load_registry(worlds_file)
        if name in reg["worlds"]:
            raise HTTPException(400, "Un monde porte déjà ce nom")
        path = unique_path(worlds_dir, name)
        target = connect(path)
        start = config.world_start_time
        init_world_state(target, start)
        for table in (
            "locations",
            "characters",
            "schedules",
            "schedule_overrides",
            "facts",
            "relations",
        ):
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            if not rows:
                continue
            columns = ",".join(rows[0].keys())
            placeholders = ",".join("?" for _ in rows[0])
            target.executemany(
                f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",
                [tuple(row) for row in rows],
            )
        positions = conn.execute(
            "SELECT character_id, location_id, note FROM location_history WHERE end_time IS NULL"
        ).fetchall()
        for row in positions:
            target.execute(
                "INSERT INTO location_history (character_id, location_id, start_time, note) VALUES (?, ?, ?, ?)",
                (row["character_id"], row["location_id"], start, row["note"]),
            )
        rules = conn.execute("SELECT content FROM world_rules WHERE id = 1").fetchone()
        target.execute(
            "INSERT INTO world_rules (id, content) VALUES (1, ?)",
            (rules["content"] if rules else "",),
        )
        target.commit()
        target.close()
        reg["worlds"][name] = str(path.relative_to(config.base_dir))
        save_registry(worlds_file, reg)
        return {"name": name}

    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


def sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


config = load_config()
app = create_app(config)
