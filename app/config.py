"""Settings from environment variables (optionally seeded from a local .env file).

Secrets (tokens) come only from the environment, never from code or request bodies.
Real environment variables win over .env values.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


@dataclass(frozen=True)
class Settings:
    database_path: str
    pack_dir: str
    analyst_token: str
    reviewer_token: str
    llm_mode: str
    ollama_url: str
    ollama_model: str
    llm_timeout_s: float
    llm_max_retries: int
    llm_max_output_tokens: int
    review_expiry_hours: float
    approval_validity_hours: float
    replay_path: str
    skip_model_when_absent: bool


def load_settings(env_file: str | Path = ".env") -> Settings:
    env = {**_read_dotenv(Path(env_file)), **os.environ}
    return Settings(
        database_path=env.get("DATABASE_PATH", "var/kasparro.db"),
        pack_dir=env.get("PACK_DIR", "../Kasparro_AI_Engineer_Experienced"),
        analyst_token=env.get("ANALYST_TOKEN", ""),
        reviewer_token=env.get("REVIEWER_TOKEN", ""),
        llm_mode=env.get("LLM_MODE", "replay"),
        ollama_url=env.get("OLLAMA_URL", "http://localhost:11434"),
        ollama_model=env.get("OLLAMA_MODEL", "qwen2.5:7b"),
        llm_timeout_s=float(env.get("LLM_TIMEOUT_S", "420")),
        llm_max_retries=int(env.get("LLM_MAX_RETRIES", "2")),
        llm_max_output_tokens=int(env.get("LLM_MAX_OUTPUT_TOKENS", "500")),
        review_expiry_hours=float(env.get("REVIEW_EXPIRY_HOURS", "72")),
        approval_validity_hours=float(env.get("APPROVAL_VALIDITY_HOURS", "168")),
        replay_path=env.get("REPLAY_PATH", "replay/recordings.jsonl"),
        skip_model_when_absent=env.get("SKIP_MODEL_WHEN_ABSENT", "true").strip().lower() in ("1", "true", "yes"),
    )
