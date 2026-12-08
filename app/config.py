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
    json_mode: str = "json_object"              # json_object | json_schema | json_schema_strict | none
    fast_path: bool = True
    on_failure: str = "rules"                   # rules | clarify
    max_retries: int = 1
    api_key_env: str | None = None


@dataclass(frozen=True)
class STTConfig:
    provider: str = "faster_whisper"      # faster_whisper | scripted
    model: str = "small"                  # plan: small multilingual; "base" only if accuracy survives
    device: str = "cpu"                   # cpu (INT8, no CUDA/cuDNN needed) | cuda
    compute_type: str = "int8"            # int8 on CPU; float16 / int8_float16 on CUDA
    beam_size: int = 1
    language_mode: str = "session"        # session (1 encoder pass) | auto (detect first, +~1 s)
    allowed_languages: tuple[str, ...] = ("Hindi", "English")
    cpu_threads: int = 4                  # tune on the laptop with voice_bench (more is not always faster)
    temperature: float = 0.0              # single greedy pass; no slow temperature fallback
    max_new_tokens: int = 128
    min_avg_logprob: float = -1.0         # below -> "please repeat" (CS18), never a guess
    max_no_speech_prob: float = 0.6


@dataclass(frozen=True)
class TTSConfig:
    provider: str = "kokoro"              # kokoro | silent
    voice_hindi: str = "hf_alpha"
    voice_english: str = "af_heart"
    speed: float = 1.0
    device: str | None = None             # None = Kokoro default (cuda if available, else cpu)


@dataclass(frozen=True)
class AppConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    ai_languages: tuple[str, ...] = ("Hindi",)
    stt: STTConfig = field(default_factory=STTConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)


def load_config(path: str | Path | None) -> AppConfig:
    if path is None or not Path(path).is_file():
        return AppConfig()
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    llm = LLMConfig(**data.get("llm", {}))
    if llm.provider not in ("rules", "openai_compatible"):
        raise ValueError(f"unknown llm.provider {llm.provider!r}")
    languages = tuple(data.get("policy", {}).get("ai_languages", ["Hindi"]))
    stt_data = dict(data.get("stt", {}))
    if "allowed_languages" in stt_data:
        stt_data["allowed_languages"] = tuple(stt_data["allowed_languages"])
    stt, tts = STTConfig(**stt_data), TTSConfig(**data.get("tts", {}))
    if stt.provider not in ("faster_whisper", "scripted") or tts.provider not in ("kokoro", "silent"):
        raise ValueError("unknown stt/tts provider")
    return AppConfig(llm=llm, ai_languages=languages, stt=stt, tts=tts)


def build_interpreter(config: LLMConfig):
    if config.provider == "rules":
        return RuleInterpreter()
    backend = OpenAICompatibleBackend(
        config.base_url, config.model, timeout_s=config.timeout_s, temperature=config.temperature,
        max_tokens=config.max_tokens, json_mode=config.json_mode, api_key_env=config.api_key_env)
    return LLMInterpreter(backend, max_retries=config.max_retries, fast_path=config.fast_path,
                          on_failure=config.on_failure)


def build_stt(config: STTConfig):
    from app.voice.stt import ConfidencePolicy, FasterWhisperSTT, ScriptedSTT

    policy = ConfidencePolicy(min_avg_logprob=config.min_avg_logprob,
                              max_no_speech_prob=config.max_no_speech_prob)
    if config.provider == "scripted":
        return ScriptedSTT(), policy
    return FasterWhisperSTT(config.model, device=config.device, compute_type=config.compute_type,
                            beam_size=config.beam_size, language_mode=config.language_mode,
                            allowed=config.allowed_languages, cpu_threads=config.cpu_threads,
                            temperature=config.temperature,
                            max_new_tokens=config.max_new_tokens), policy


def build_tts(config: TTSConfig):
    from app.voice.tts import KokoroTTS, SilentTTS

    if config.provider == "silent":
        return SilentTTS()
    return KokoroTTS(voices={"Hindi": config.voice_hindi, "English": config.voice_english},
                     speed=config.speed, device=config.device)
