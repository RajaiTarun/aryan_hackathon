"""Start-of-demo warm-up and readiness check.

Runs once before the first call so the first turn is not a cold one (model loads, first LLM
call, first Kokoro pass), and says loudly when something the demo depends on is missing:
an unreachable LLM server means every turn silently uses the rule interpreter, which the
presenter must know before starting. Nothing here is a benchmark; timings are printed only
to confirm the stack answered.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from app.config import AppConfig, build_interpreter
from app.conversation.actions import DialogueView

PROBE_TEXT = "Parachute 500 ml ke 10 piece bhej do"


@dataclass
class Readiness:
    timings: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.warnings

    def lines(self) -> list[str]:
        done = ", ".join(f"{k} {v:.1f}s" for k, v in self.timings.items())
        out = [f"warm-up: {done or 'nothing to warm'}"]
        out += [f"WARNING: {w}" for w in self.warnings]
        return out


def warm_up(config: AppConfig, *, stt=None, tts=None, interpreter=None) -> Readiness:
    r = Readiness()
    audio = None
    if tts is not None:
        started = time.perf_counter()
        try:
            audio = tts.synthesize("नमस्ते, Parachute 500 ml दस पीस।", "Hindi").audio
            tts.synthesize("Your order is placed.", "English")
            r.timings["tts"] = time.perf_counter() - started
        except Exception as exc:  # noqa: BLE001 - report, never crash the server
            r.warnings.append(f"TTS failed ({type(exc).__name__}: {exc}); agent audio will be missing")
    if stt is not None and audio is not None:
        started = time.perf_counter()
        try:
            stt.transcribe(audio, language_hint="Hindi")
            r.timings["stt"] = time.perf_counter() - started
        except Exception as exc:  # noqa: BLE001
            r.warnings.append(f"STT failed ({type(exc).__name__}: {exc}); use typed input")
    if config.llm.provider != "rules":
        interp = interpreter or build_interpreter(config.llm)
        started = time.perf_counter()
        result = interp.interpret(PROBE_TEXT, DialogueView(state="discovery", language="Hindi"))
        r.timings["llm"] = time.perf_counter() - started
        stats = getattr(interp, "stats", {})
        if stats.get("fallbacks"):
            r.warnings.append(
                f"LLM server at {config.llm.base_url} did not answer correctly (model "
                f"{config.llm.model}); every turn will use the rule interpreter. Start the "
                "server or run with config/demo.toml.")
        elif not any(a.type == "order_item" and a.quantity == 10 for a in result.actions):
            r.warnings.append(f"LLM answered but misread the probe utterance: "
                              f"{[a.type for a in result.actions]}")
    return r
