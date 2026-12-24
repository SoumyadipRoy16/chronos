"""Idempotent local application initialization."""

from __future__ import annotations

from pathlib import Path

from chronos.storage.db import initialize_database

DEFAULT_CONFIG = """# Chronos local configuration
# Database defaults to ~/.chronos/chronos.db; override with CHRONOS_DB_PATH.
[llm]
model = "ollama/llama3.2"
api_base = "http://localhost:11434"
allow_cloud_fallback = false
max_steps = 8
timeout = 60
"""


def initialize() -> tuple[Path, Path]:
    """Initialize storage and create a default config without overwriting edits."""
    db_path = initialize_database()
    config_path = Path.home() / ".chronos/config.toml"
    config_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with config_path.open("x", encoding="utf-8") as config_file:
            config_file.write(DEFAULT_CONFIG)
    except FileExistsError:
        if not config_path.is_file():
            raise OSError(f"Config path is not a file: {config_path}") from None
    return db_path, config_path
