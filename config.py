"""Configuration: .env file + environment variables + profile.yaml.

Stdlib only. profile.yaml is parsed with a deliberately small YAML subset
parser supporting exactly what profiles use: flat `key: value` scalars,
inline lists `[a, b]`, and block lists (`key:` followed by `- item` lines).
Anything outside that subset raises a clear error instead of guessing.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _parse_scalar(raw: str):
    raw = raw.strip()
    if raw == "" or raw == "~":
        return None
    if raw.startswith("[") and raw.endswith("]"):
        inner = raw[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in inner.split(",")]
    if (raw.startswith('"') and raw.endswith('"')) or (raw.startswith("'") and raw.endswith("'")):
        return raw[1:-1]
    low = raw.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        pass
    return raw


def parse_simple_yaml(text: str) -> dict:
    """Parse the restricted YAML subset used by profile.yaml."""
    result: dict = {}
    current_list_key: str | None = None
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            if current_list_key is None:
                raise ValueError(f"profile line {lineno}: list item without a key")
            result[current_list_key].append(_parse_scalar(stripped[2:]))
            continue
        if ":" not in line:
            raise ValueError(f"profile line {lineno}: expected 'key: value', got {line!r}")
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if value == "":
            result[key] = []
            current_list_key = key
        else:
            result[key] = _parse_scalar(value)
            current_list_key = None
    return result


@dataclass
class Config:
    mode: str = "mock"                       # "mock" | "live"
    model_api_key: str = ""
    model: str = ""
    max_minutes_per_run: float = 20.0
    max_pages_per_run: int = 50
    max_tokens_per_run: int = 200_000
    max_runs_per_day: int = 6
    run_expiry_minutes: float = 30.0
    allowlist: list[str] = field(default_factory=lambda: ["make.fun"])
    profile_path: str = "profile.yaml"
    trace_dir: str = "traces"
    workdir: Path = field(default_factory=lambda: Path("."))

    @property
    def live(self) -> bool:
        return self.mode == "live"


def _load_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def load_config(workdir: str | Path = ".") -> Config:
    workdir = Path(workdir)
    file_env = _load_dotenv(workdir / ".env")

    def get(name: str, default: str = "") -> str:
        return os.environ.get(name, file_env.get(name, default))

    allowlist_raw = get("WARDEN_ALLOWLIST", "make.fun")
    cfg = Config(
        mode=get("WARDEN_MODE", "mock"),
        model_api_key=get("WARDEN_MODEL_API_KEY", ""),
        model=get("WARDEN_MODEL", ""),
        max_minutes_per_run=float(get("WARDEN_MAX_MINUTES_PER_RUN", "20")),
        max_pages_per_run=int(get("WARDEN_MAX_PAGES_PER_RUN", "50")),
        max_tokens_per_run=int(get("WARDEN_MAX_TOKENS_PER_RUN", "200000")),
        max_runs_per_day=int(get("WARDEN_MAX_RUNS_PER_DAY", "6")),
        run_expiry_minutes=float(get("WARDEN_RUN_EXPIRY_MINUTES", "30")),
        allowlist=[d.strip() for d in allowlist_raw.split(",") if d.strip()],
        profile_path=get("WARDEN_PROFILE", "profile.yaml"),
        trace_dir=get("WARDEN_TRACE_DIR", "traces"),
        workdir=workdir,
    )
    return cfg


@dataclass
class Profile:
    name: str = "sample"
    country: str = "JP"
    skills: list[str] = field(default_factory=list)
    categories_include: list[str] = field(default_factory=list)
    categories_exclude: list[str] = field(default_factory=list)
    max_entry_fee_usd: float = 0.0
    min_hours_to_deadline: float = 48.0
    max_effort_hours: float = 20.0

    def profile_hash(self) -> str:
        import hashlib
        import json
        blob = json.dumps(self.__dict__, sort_keys=True)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def load_profile(path: str | Path) -> Profile:
    data = parse_simple_yaml(Path(path).read_text(encoding="utf-8"))
    known = {f for f in Profile.__dataclass_fields__}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown profile keys: {sorted(unknown)}")
    return Profile(**{k: v for k, v in data.items() if k in known})
