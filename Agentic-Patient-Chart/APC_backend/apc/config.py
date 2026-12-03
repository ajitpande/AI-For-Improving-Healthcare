"""Runtime configuration, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value if value not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    # Layer E: clinical data and knowledge
    fhir_base_url: str | None = field(default_factory=lambda: _env("FHIR_BASE_URL"))  # None = local JSON store
    data_dir: Path = field(default_factory=lambda: Path(_env("APC_DATA_DIR", str(ROOT / "data" / "fhir"))))
    snowstorm_url: str | None = field(default_factory=lambda: _env("SNOWSTORM_URL"))  # None = built-in SNOMED subset
    snomed_edition: str = field(default_factory=lambda: _env("SNOMED_EDITION", "http://snomed.info/sct/731000124108"))  # US Edition
    # Layer F: cross-cutting
    llm_provider: str = field(default_factory=lambda: _env("APC_LLM_PROVIDER", "template"))  # template | anthropic
    llm_model: str = field(default_factory=lambda: _env("APC_LLM_MODEL", "claude-sonnet-5-5"))
    judge_model: str = field(default_factory=lambda: _env("APC_JUDGE_MODEL", "claude-haiku-5-5"))
    audit_path: Path = field(default_factory=lambda: Path(_env("APC_AUDIT_PATH", str(ROOT / "data" / "audit.jsonl"))))
    # Layer B / C budgets
    session_ttl_hours: int = field(default_factory=lambda: int(_env("SESSION_TTL_HOURS", "12")))
    max_agent_steps: int = field(default_factory=lambda: int(_env("MAX_AGENT_STEPS", "8")))
    max_search_results: int = field(default_factory=lambda: int(_env("MAX_SEARCH_RESULTS", "200")))


settings = Settings()
