"""Demo configuration (plan V5 §3): providers, model IDs and feature flags in one file.

Load with ``load_config("config/demo.toml")``. Secrets are never stored here: an optional
remote provider reads its key from the environment variable named in ``api_key_env``.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from app.conversation.llm import LLMInterpreter, OpenAICompatibleBackend
from app.conversation.rules import RuleInterpreter


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "rules"                     # rules | openai_compatible
    base_url: str = "http://127.0.0.1:8080/v1"  # llama-server default; Ollama: :11434/v1
    model: str = "qwen3-4b"
    timeout_s: float = 20.0
    temperature: float = 0.0
    max_tokens: int = 256
    json_mode: str = "json_schema"              # json_schema | json_object | none
    fast_path: bool = True
    on_failure: str = "rules"                   # rules | clarify
    max_retries: int = 1
    api_key_env: str | None = None


@dataclass(frozen=True)
class AppConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    ai_languages: tuple[str, ...] = ("Hindi",)


def load_config(path: str | Path | None) -> AppConfig:
    if path is None or not Path(path).is_file():
        return AppConfig()
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    llm = LLMConfig(**data.get("llm", {}))
    if llm.provider not in ("rules", "openai_compatible"):
        raise ValueError(f"unknown llm.provider {llm.provider!r}")
    languages = tuple(data.get("policy", {}).get("ai_languages", ["Hindi"]))
    return AppConfig(llm=llm, ai_languages=languages)


def build_interpreter(config: LLMConfig):
    if config.provider == "rules":
        return RuleInterpreter()
    backend = OpenAICompatibleBackend(
        config.base_url, config.model, timeout_s=config.timeout_s, temperature=config.temperature,
        max_tokens=config.max_tokens, json_mode=config.json_mode, api_key_env=config.api_key_env)
    return LLMInterpreter(backend, max_retries=config.max_retries, fast_path=config.fast_path,
                          on_failure=config.on_failure)
