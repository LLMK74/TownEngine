import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULTS = {
    "llm": {
        "url": "http://localhost:5001",
        "model": "local",
        "temperature": 0.9,
        "top_p": 0.95,
        "top_k": 64,
        "min_p": 0.05,
        "repeat_penalty": 1.08,
        "repeat_range": 2048,
        "dry_base": 1.75,
        "dry_multiplier": 0.8,
        "dry_range": 2048,
        "thinking_world": True,
        "thinking_scene": False,
        "thinking_max_tokens": 3072,
    },
    "world": {"start_time": "2087-03-15T08:00", "minutes_per_message": 2},
    "server": {"host": "127.0.0.1", "port": 8420},
    "context": {
        "recent_budget_tokens": 40960,
        "max_context_tokens": 24576,
        "chars_per_token": 4,
        "max_reply_chars": 600,
    },
    "kev": {"provider": "kev", "url": "http://127.0.0.1:8008", "model": "kev-latest", "guide": True},
    "variation": {"enabled": True},
}


@dataclass
class Config:
    llm_url: str
    llm_model: str
    world_start_time: str
    minutes_per_message: int
    recent_budget_tokens: int
    chars_per_token: int
    server_host: str
    server_port: int
    base_dir: Path
    llm_temperature: float = 0.9
    llm_top_p: float = 0.95
    llm_top_k: int = 64
    llm_min_p: float = 0.05
    llm_repeat_penalty: float = 1.08
    llm_repeat_range: int = 2048
    llm_dry_base: float = 1.75
    llm_dry_multiplier: float = 0.8
    llm_dry_range: int = 2048
    llm_thinking_world: bool = True
    llm_thinking_scene: bool = False
    llm_thinking_max_tokens: int = 3072
    max_context_tokens: int = 24576
    max_reply_chars: int = 600
    kev_url: str = "http://127.0.0.1:8008"
    kev_model: str = "kev-latest"
    kev_provider: str = "kev"
    kev_guide: bool = True
    variation_enabled: bool = True

    @property
    def db_path(self) -> Path:
        return self.base_dir / "data" / "townengine.db"

    @property
    def world_rules_file(self) -> Path:
        return self.base_dir / "data" / "world_rules.md"


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: Path | None = None) -> Config:
    base_dir = Path.cwd()
    data = dict(DEFAULTS)
    candidates = [path] if path else [base_dir / "config.toml", Path(__file__).resolve().parent.parent / "config.toml"]
    for candidate in candidates:
        if candidate and candidate.exists():
            with open(candidate, "rb") as fh:
                data = _merge(data, tomllib.load(fh))
            base_dir = candidate.resolve().parent
            break
    return Config(
        llm_url=data["llm"]["url"].rstrip("/"),
        llm_model=data["llm"]["model"],
        llm_temperature=float(data["llm"]["temperature"]),
        llm_top_p=float(data["llm"]["top_p"]),
        llm_top_k=int(data["llm"]["top_k"]),
        llm_min_p=float(data["llm"]["min_p"]),
        llm_repeat_penalty=float(data["llm"]["repeat_penalty"]),
        llm_repeat_range=int(data["llm"]["repeat_range"]),
        llm_dry_base=float(data["llm"]["dry_base"]),
        llm_dry_multiplier=float(data["llm"]["dry_multiplier"]),
        llm_dry_range=int(data["llm"]["dry_range"]),
        llm_thinking_world=bool(data["llm"]["thinking_world"]),
        llm_thinking_scene=bool(data["llm"]["thinking_scene"]),
        llm_thinking_max_tokens=int(data["llm"]["thinking_max_tokens"]),
        world_start_time=data["world"]["start_time"],
        minutes_per_message=int(data["world"]["minutes_per_message"]),
        recent_budget_tokens=int(data["context"]["recent_budget_tokens"]),
        chars_per_token=int(data["context"]["chars_per_token"]),
        server_host=data["server"]["host"],
        server_port=int(data["server"]["port"]),
        base_dir=base_dir,
        max_context_tokens=int(data["context"]["max_context_tokens"]),
        max_reply_chars=int(data["context"]["max_reply_chars"]),
        kev_url=data["kev"]["url"].rstrip("/"),
        kev_model=data["kev"]["model"],
        kev_provider=data["kev"]["provider"],
        kev_guide=bool(data["kev"].get("guide", True)),
        variation_enabled=bool(data["variation"]["enabled"]),
    )
