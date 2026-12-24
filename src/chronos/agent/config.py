"""Local-first model configuration. Credentials remain in the environment."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class AgentSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(default="ollama/llama3.2", min_length=1)
    api_base: str = "http://localhost:11434"
    allow_cloud_fallback: bool = False
    max_steps: int = Field(default=8, ge=1, le=20)
    timeout: float = Field(default=60, gt=0, le=300)
    openai_fallback_model: str = "openai/gpt-4o-mini"
    anthropic_fallback_model: str = "anthropic/claude-sonnet-4-5"

    def candidates(self) -> list[str]:
        candidates = [self.model]
        if self.allow_cloud_fallback and self.model.startswith(
            ("ollama/", "ollama_chat/")
        ):
            if os.environ.get("OPENAI_API_KEY"):
                candidates.append(self.openai_fallback_model)
            if os.environ.get("ANTHROPIC_API_KEY"):
                candidates.append(self.anthropic_fallback_model)
        return list(dict.fromkeys(candidates))


def load_settings(
    *,
    model: str | None = None,
    max_steps: int | None = None,
    allow_cloud_fallback: bool | None = None,
) -> AgentSettings:
    path = Path.home() / ".chronos/config.toml"
    data = (
        tomllib.loads(path.read_text(encoding="utf-8")).get("llm", {})
        if path.exists()
        else {}
    )
    if not isinstance(data, dict):
        raise ValueError("The llm configuration must be a table")
    data = dict(data)
    if model or os.environ.get("CHRONOS_MODEL"):
        data["model"] = model or os.environ["CHRONOS_MODEL"]
    if os.environ.get("OLLAMA_API_BASE"):
        data["api_base"] = os.environ["OLLAMA_API_BASE"]
    if max_steps is not None:
        data["max_steps"] = max_steps
    if allow_cloud_fallback is not None:
        data["allow_cloud_fallback"] = allow_cloud_fallback
    try:
        return AgentSettings.model_validate(data)
    except ValidationError:
        raise ValueError("Invalid [llm] settings in config.toml") from None
