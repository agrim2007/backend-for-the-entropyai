"""Configuration loaded from environment variables. No secrets are hardcoded."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")


def _str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _float_or_none(name: str, default: float | None) -> float | None:
    raw = os.getenv(name)
    if raw is None:
        return default
    raw = raw.strip()
    if raw == "":
        return None
    return float(raw)


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    source_mode: str = "file"
    trace_mode: str = "synthetic"
    replay_mode: str = "mock"

    n8n_base_url: str = ""
    n8n_api_key: str = ""
    n8n_mcp_url: str = ""
    n8n_mcp_token: str = ""

    llm_provider: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_base_url: str = ""
    llm_proxy_allowlist: list[str] = field(default_factory=list)

    write_mode_default: str = "A"
    database_url: str = "sqlite:///./entropyai.db"

    target_cost_inr: float | None = 3.0
    target_latency_s: float | None = 8.0

    price_per_llm_call_inr: float = 1.0
    score_tolerance: float = 5.0
    fairness_tolerance: float = 2.0
    retry_heavy_threshold: float = 0.05
    prompt_similarity_threshold: float = 0.5
    max_repair_attempts: int = 3
    monthly_runs_assumption: int = 1000
    trace_limit: int = 100

    data_dir: Path = ROOT_DIR / "data"
    workflows_dir: Path = ROOT_DIR / "data" / "workflows"
    fixtures_dir: Path = ROOT_DIR / "data" / "fixtures"
    snapshots_dir: Path = ROOT_DIR / "data" / "snapshots"
    backups_dir: Path = ROOT_DIR / "data" / "originals"
    created_dir: Path = ROOT_DIR / "data" / "workflows" / "created"

    @property
    def repair_dir(self) -> Path:
        return self.fixtures_dir / "repair"

    @property
    def heldout_dir(self) -> Path:
        return self.fixtures_dir / "heldout"

    @property
    def fairness_dir(self) -> Path:
        return self.fixtures_dir / "fairness"

    def with_overrides(self, **kwargs: Any) -> Settings:
        """Return a copy with selected fields replaced, keeping derived paths consistent."""
        updated = replace(self, **kwargs)
        if "data_dir" in kwargs and not ({"workflows_dir", "fixtures_dir", "snapshots_dir"} & set(kwargs)):
            updated = replace(
                updated,
                workflows_dir=updated.data_dir / "workflows",
                fixtures_dir=updated.data_dir / "fixtures",
                snapshots_dir=updated.data_dir / "snapshots",
                created_dir=updated.data_dir / "workflows" / "created",
            )
        if "data_dir" in kwargs and "backups_dir" not in kwargs:
            updated = replace(updated, backups_dir=updated.data_dir / "originals")
        return updated


def load_settings(**overrides: Any) -> Settings:
    """Build settings from environment variables plus optional overrides."""
    allow = [item.strip() for item in _str("LLM_PROXY_ALLOWLIST").split(",") if item.strip()]
    env_values: dict[str, Any] = {
        "source_mode": _str("SOURCE_MODE", "file").lower() or "file",
        "trace_mode": _str("TRACE_MODE", "synthetic").lower() or "synthetic",
        "replay_mode": _str("REPLAY_MODE", "mock").lower() or "mock",
        "n8n_base_url": _str("N8N_BASE_URL"),
        "n8n_api_key": _str("N8N_API_KEY"),
        "n8n_mcp_url": _str("N8N_MCP_URL"),
        "n8n_mcp_token": _str("N8N_MCP_TOKEN"),
        "llm_provider": _str("LLM_PROVIDER"),
        "llm_api_key": _str("LLM_API_KEY"),
        "llm_model": _str("LLM_MODEL"),
        "llm_base_url": _str("LLM_BASE_URL"),
        "llm_proxy_allowlist": allow,
        "write_mode_default": _str("WRITE_MODE_DEFAULT", "A").upper() or "A",
        "database_url": _str("DATABASE_URL", "sqlite:///./entropyai.db") or "sqlite:///./entropyai.db",
        "target_cost_inr": _float_or_none("TARGET_COST_INR", 3.0),
        "target_latency_s": _float_or_none("TARGET_LATENCY_S", 8.0),
        "price_per_llm_call_inr": _float_or_none("PRICE_PER_LLM_CALL_INR", 1.0) or 0.0,
        "max_repair_attempts": _int("MAX_REPAIR_ATTEMPTS", 3),
    }
    settings = Settings(**env_values)
    if overrides:
        settings = settings.with_overrides(**overrides)
    return settings


def data_path(settings: Settings, relative: str) -> Path:
    """Resolve a path relative to the configured data directory."""
    return settings.data_dir / relative
