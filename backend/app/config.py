from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
ENV_PATH = BASE_DIR / ".env"
if ENV_PATH.exists():
    load_dotenv(ENV_PATH, override=False)

DATA_DIR = BASE_DIR / "data"
SECRETS_DIR = BASE_DIR / "secrets"
WORLD_DIR = DATA_DIR / "world"
AGENTS_DIR = WORLD_DIR / "agents"
LOGS_DIR = WORLD_DIR / "logs"
ARTIFACTS_DIR = WORLD_DIR / "artifacts"
WORKSPACE_DIR = WORLD_DIR / "workspace"
SHARED_INPUT_DIR = WORLD_DIR / "shared_input"
AGENT_VENV_DIR = DATA_DIR / "agent_venv"
SNAPSHOTS_DIR = WORLD_DIR / "snapshots"
SANDBOX_CONFIG_PATH = DATA_DIR / "sandbox_config.json"

PROVIDERS_PATH = DATA_DIR / "providers.json"
DEV_AUTH_PATH = DATA_DIR / "dev_auth.json"
GDRIVE_TOKEN_PATH = DATA_DIR / "gdrive_token.json"
BANDLAB_CREDS_PATH = DATA_DIR / "bandlab_creds.json"
GITHUB_CREDS_PATH = DATA_DIR / "github_creds.json"
BANDLAB_MCP_DIR = BASE_DIR / "tools" / "bandlab-mcp"
WORLD_STATE_PATH = WORLD_DIR / "world_state.json"
WORLD_MANIFEST_PATH = WORLD_DIR / "world_manifest.json"
TOOL_LOG_PATH = LOGS_DIR / "tool_runs.jsonl"


def ensure_dirs() -> None:
    for d in (
        DATA_DIR,
        SECRETS_DIR,
        WORLD_DIR,
        AGENTS_DIR,
        LOGS_DIR,
        ARTIFACTS_DIR,
        WORKSPACE_DIR,
        SHARED_INPUT_DIR,
        SNAPSHOTS_DIR,
    ):
        d.mkdir(parents=True, exist_ok=True)


def get_env_str(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def get_env_int(key: str, default: int) -> int:
    raw = os.getenv(key, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def get_env_bool(key: str, default: bool = False) -> bool:
    raw = os.getenv(key, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def resolve_credentials_path() -> Path:
    raw = get_env_str("GDRIVE_CREDENTIALS_PATH", "secrets/credentials.json")
    p = Path(raw)
    return p if p.is_absolute() else BASE_DIR / p


SETTINGS = {
    "dev_username": get_env_str("DEV_USERNAME", "dev"),
    "dev_password": get_env_str("DEV_PASSWORD", ""),
    "local_llm_base_url": get_env_str("LOCAL_LLM_BASE_URL", "http://localhost:11434/v1"),
    "local_llm_model": get_env_str("LOCAL_LLM_MODEL", "qwen2.5:7b"),
    "gdrive_folder_name": get_env_str("GDRIVE_FOLDER_NAME", "AgentMetaWorld"),
    "gdrive_auto_sync_seconds": get_env_int("GDRIVE_AUTO_SYNC_SECONDS", 120),
    "world_tick_seconds": get_env_int("WORLD_TICK_SECONDS", 12),
    "world_demo_mode": get_env_bool("WORLD_DEMO_MODE", False),
    "enable_drift_monitor": get_env_bool("ENABLE_DRIFT_MONITOR", True),
    "tools_enabled": get_env_bool("TOOLS_ENABLED", True),
    "internet_enabled": get_env_bool("INTERNET_ENABLED", True),
    "tool_mode": get_env_str("TOOL_MODE", "guarded"),  # "guarded" (default tight) | "sandboxed"
    "sandbox_mode": get_env_str("SANDBOX_MODE", "auto"),  # "auto" | "docker" | "venv"
    "shared_input_dir": get_env_str("SHARED_INPUT_DIR", ""),
    "docker_image": get_env_str("DOCKER_SANDBOX_IMAGE", "hotl-sandbox:latest"),
    "mcp_enabled": get_env_bool("MCP_GATEWAY_ENABLED", True),
    "mcp_profile": get_env_str("MCP_GATEWAY_PROFILE", "prvx"),
    "server_host": get_env_str("SERVER_HOST", "127.0.0.1"),
    "server_port": get_env_int("SERVER_PORT", 8000),
}
