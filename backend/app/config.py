from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

# Resolve all paths relative to __file__ so starting from ANY working directory works
APP_DIR = Path(__file__).resolve().parent
BACKEND_DIR = APP_DIR.parent
PROJECT_ROOT = BACKEND_DIR.parent

# Load root .env deterministically
ENV_FILE = PROJECT_ROOT / ".env"
if ENV_FILE.exists():
    load_dotenv(dotenv_path=ENV_FILE, override=False)


@dataclass(frozen=True)
class Settings:
    project_root: Path = PROJECT_ROOT
    backend_dir: Path = BACKEND_DIR
    seeds_dir: Path = BACKEND_DIR / "seeds"
    schema_sql_path: Path = APP_DIR / "db" / "schema.sql"
    frontend_dist_dir: Path = PROJECT_ROOT / "frontend" / "dist"

    data_dir: Path = BACKEND_DIR / "data"
    db_path: Path = BACKEND_DIR / "data" / "fincp_audit.db"
    traces_dir: Path = BACKEND_DIR / "data" / "traces"
    snapshots_dir: Path = BACKEND_DIR / "data" / "snapshots"
    evals_dir: Path = BACKEND_DIR / "data" / "evals"

    deepseek_api_key: str = os.getenv("DEEPSEEK_API_KEY", "")
    deepseek_base_url: str = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    deepseek_model: str = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
    # Independent adversarial AI for right-pane Copilot (must not share the same model/persona as initial screening)
    copilot_api_key: str = os.getenv("COPILOT_API_KEY", "") or os.getenv("DEEPSEEK_API_KEY", "")
    copilot_base_url: str = (os.getenv("COPILOT_BASE_URL", "") or os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")).rstrip("/")
    copilot_model: str = os.getenv("COPILOT_MODEL", "")
    llm_temperature: float = 0.0
    llm_max_tokens: int = 8192
    llm_timeout_seconds: float = 90.0


def _resolve_copilot_model(audit_model: str) -> str:
    explicit = os.getenv("COPILOT_MODEL", "").strip()
    if explicit:
        return explicit
    # Ensure the adversarial copilot defaults to a distinct model from the initial screening model
    return "deepseek-chat" if audit_model == "deepseek-reasoner" else "deepseek-reasoner"


def get_settings(custom_data_dir: Path | None = None) -> Settings:
    audit_api_key = os.getenv("DEEPSEEK_API_KEY", "")
    audit_base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    audit_model = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
    copilot_api_key = os.getenv("COPILOT_API_KEY", "").strip() or audit_api_key
    copilot_base_url = (os.getenv("COPILOT_BASE_URL", "").strip() or audit_base_url).rstrip("/")
    copilot_model = _resolve_copilot_model(audit_model)

    if custom_data_dir is not None:
        base = custom_data_dir.resolve()
        return Settings(
            data_dir=base,
            db_path=base / "fincp_audit.db",
            traces_dir=base / "traces",
            snapshots_dir=base / "snapshots",
            evals_dir=base / "evals",
            deepseek_api_key=audit_api_key,
            deepseek_base_url=audit_base_url,
            deepseek_model=audit_model,
            copilot_api_key=copilot_api_key,
            copilot_base_url=copilot_base_url,
            copilot_model=copilot_model,
        )
    return Settings(
        deepseek_api_key=audit_api_key,
        deepseek_base_url=audit_base_url,
        deepseek_model=audit_model,
        copilot_api_key=copilot_api_key,
        copilot_base_url=copilot_base_url,
        copilot_model=copilot_model,
    )
