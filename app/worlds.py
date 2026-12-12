import json
import re
from pathlib import Path


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "monde"


def load_registry(file: Path) -> dict:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {"current": None, "worlds": {}}
    if not isinstance(data, dict) or not isinstance(data.get("worlds"), dict):
        return {"current": None, "worlds": {}}
    data.setdefault("current", None)
    return data


def save_registry(file: Path, registry: dict) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(
        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def bootstrap(base_dir: Path, worlds_file: Path, legacy_db: Path) -> dict:
    registry = load_registry(worlds_file)
    if not registry["worlds"] and legacy_db.exists():
        registry["worlds"]["townengine"] = str(legacy_db.relative_to(base_dir))
    if not registry["current"] or registry["current"] not in registry["worlds"]:
        if registry["worlds"]:
            registry["current"] = next(iter(registry["worlds"]))
        else:
            name = "Premier monde"
            registry["worlds"][name] = str(
                unique_path(base_dir / "data" / "worlds", name).relative_to(base_dir)
            )
            registry["current"] = name
    save_registry(worlds_file, registry)
    return registry


def world_entries(base_dir: Path, registry: dict) -> list[dict]:
    from .db import connect

    entries = []
    for name, rel in registry.get("worlds", {}).items():
        path = base_dir / rel
        if not path.exists():
            continue
        world_conn = connect(path)
        row = world_conn.execute("SELECT world_time FROM world_state WHERE id = 1").fetchone()
        entries.append({"name": name, "world_time": row["world_time"] if row else None})
        world_conn.close()
    return entries


def unique_path(directory: Path, name: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{slugify(name)}.db"
    n = 2
    while path.exists():
        path = directory / f"{slugify(name)}-{n}.db"
        n += 1
    return path
