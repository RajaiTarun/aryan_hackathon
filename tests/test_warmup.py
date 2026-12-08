"""Demo readiness: warm-up runs the stack once and flags a dead LLM server loudly."""

from __future__ import annotations

import json
from dataclasses import replace

from app.config import AppConfig, LLMConfig
from app.conversation.actions import DialogueView
from app.conversation.llm import BackendError, LLMInterpreter
from app.server.runtime import DemoRuntime, open_runtime_db
from app.server.warmup import warm_up
from app.voice.stt import ScriptedSTT
from app.voice.tts import SilentTTS


class _Dead:
    def complete(self, messages, schema):
        raise BackendError("connection refused")


class _Good:
    def complete(self, messages, schema):
        return json.dumps({"language": "Hindi", "actions": [
            {"type": "order_item", "sku_hint": "Parachute 500 ml", "quantity": 10}]})


LLM = AppConfig(llm=replace(LLMConfig(), provider="openai_compatible", model="qwen3-4b"))


def test_rules_config_with_voice_warms_tts_and_stt():
    r = warm_up(AppConfig(), stt=ScriptedSTT(["नमस्ते"]), tts=SilentTTS())
    assert r.ok and set(r.timings) == {"tts", "stt"}


def test_dead_llm_server_is_a_loud_warning_not_a_crash():
    r = warm_up(LLM, interpreter=LLMInterpreter(_Dead()))
    assert not r.ok and "rule interpreter" in r.warnings[0]
    assert any(line.startswith("WARNING") for line in r.lines())


def test_working_llm_is_ready():
    r = warm_up(LLM, interpreter=LLMInterpreter(_Good()))
    assert r.ok and "llm" in r.timings


def test_status_reports_llm_fallbacks(imported_db):
    conn = open_runtime_db(imported_db, None, fresh=True)
    rt = DemoRuntime(conn, LLM, source_db=imported_db, stt=None, tts=SilentTTS(),
                     interpreter=LLMInterpreter(_Dead()))
    assert rt.status()["llm_fallbacks"] == 0
    rt.interpreter.interpret("Parachute 500 ml ke 10 piece",
                             DialogueView(state="discovery", language="Hindi"))
    assert rt.status()["llm_fallbacks"] == 1
