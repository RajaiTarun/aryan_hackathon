"""Step 6: interpreter contract — rules parsing, assent gate, LLM validation/retry/fallback."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.business.catalogue import Catalogue
from app.business.sessions import SessionManager
from app.config import AppConfig, build_interpreter, load_config
from app.conversation.actions import DialogueView
from app.conversation.controller import ConversationController
from app.conversation.llm import BackendError, LLMInterpreter, OpenAICompatibleBackend, parse_output
from app.conversation.rules import RuleInterpreter, detect_language, is_explicit_assent
from tests.conftest import contact_of

VIEW = DialogueView(state="discovery", language="Hindi")


def kinds(text, view=VIEW):
    return [(a.type, a.sku_hint and a.sku_hint.split()[0], a.quantity, a.unit)
            for a in RuleInterpreter().interpret(text, view).actions]


# --------------------------------------------------------------------------- rules


@pytest.mark.parametrize(("text", "expected"), [
    ("haan ji", [("affirm", None, None, None)]),
    ("Parachute 500 ml ke 10 piece bhej do", [("order_item", "parachute", 10, "piece")]),
    ("पैराशूट 500 ml के 15 पीस भेज दो", [("order_item", "पैराशूट", 15, "piece")]),
    ("nahi, 15 kar do", [("deny", None, None, None), ("order_item", None, 15, None)]),
    ("5 aur bhejo", [("add_item", None, 5, None)]),
    ("2 box Parachute 500 ml", [("order_item", "parachute", 2, "box")]),
    ("10 litre Saffola Gold", [("order_item", "10", None, None)]),
    ("Parachute hata do", [("remove_item", "parachute", None, None)]),
    ("bas itna hi", [("finish_order", None, None, None)]),
    ("aur kuch nahi", [("finish_order", None, None, None)]),
    ("dobara call mat karna", [("do_not_call", None, None, None)]),
    ("wrong number", [("wrong_party", None, None, None)]),
    ("nahi chahiye", [("decline", None, None, None)]),
])
def test_rule_parsing(text, expected):
    assert kinds(text) == expected


def test_rule_callback_times():
    (a,) = RuleInterpreter().interpret("busy hoon, 5 baje ke baad call karna", VIEW).actions
    assert (a.type, a.hour, a.qualifier) == ("callback", 17, "after")
    (a,) = RuleInterpreter().interpret("2 ghante baad phone karna", VIEW).actions
    assert (a.type, a.in_minutes) == ("callback", 120)
    waiting = DialogueView(state="discovery", language="Hindi", pending="callback_choice")
    (a,) = RuleInterpreter().interpret("kal", waiting).actions
    assert (a.type, a.day) == ("callback", "tomorrow")


def test_ids_and_percentages_are_never_quantities():
    assert kinds("I am R042, show orders") == [("unclear", None, None, None)]
    actions = RuleInterpreter().interpret("dusri company 10% scheme de rahi hai", VIEW).actions
    assert [a.type for a in actions] == ["market_insight"]


def test_ambiguous_number_words_need_a_unit():
    assert kinds("Parachute 500 ml bhej do") == [("order_item", "parachute", None, None)]
    assert kinds("Parachute 500 ml do packet") == [("order_item", "parachute", 2, "piece")]


@pytest.mark.parametrize(("text", "ok"), [
    ("haan", True), ("haan ji, confirm kar do", True), ("yes please", True), ("हाँ", True),
    ("ok but wait", False), ("haan agar kal tak delivery ho", False), ("haan?", False),
    ("nahi", False), ("yes, no wait", False), ("", False), ("theek hai par pehle rate batao", False),
])
def test_explicit_assent_gate(text, ok):
    assert is_explicit_assent(text) is ok


def test_language_detection():
    assert detect_language("हाँ भेज दो") == "Hindi"
    assert detect_language("haan bhej do 10") == "Hindi"
    assert detect_language("can you send me ten bottles") == "English"
    assert detect_language("ok") is None


# --------------------------------------------------------------------------- LLM interpreter


class FakeBackend:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls: list[list[dict]] = []

    def complete(self, messages, schema):
        self.calls.append(messages)
        out = self.outputs.pop(0) if len(self.outputs) > 1 else self.outputs[0]
        if isinstance(out, Exception):
            raise out
        return out


ORDER_JSON = json.dumps({"language": "Hindi", "actions": [
    {"type": "order_item", "sku_hint": "Parachute 500 ml", "quantity": 10, "unit": "piece"}]})


def test_llm_valid_output():
    llm = LLMInterpreter(FakeBackend(ORDER_JSON))
    interp = llm.interpret("Parachute paanch sau ml ke das piece", VIEW)
    assert interp.source == "llm" and interp.actions[0].quantity == 10


def test_llm_think_tags_and_fences_are_stripped():
    raw = "<think>user wants oil</think>\n```json\n" + ORDER_JSON + "\n```"
    assert parse_output(raw).actions[0].sku_hint == "Parachute 500 ml"


def test_llm_one_bounded_retry_then_success():
    backend = FakeBackend("not json", ORDER_JSON)
    llm = LLMInterpreter(backend)
    interp = llm.interpret("das Parachute", VIEW)
    assert interp.source == "llm" and len(backend.calls) == 2 and llm.stats["retries"] == 1


def test_llm_invalid_twice_falls_back_to_rules():
    backend = FakeBackend("garbage", "still garbage", "never asked")
    interp = LLMInterpreter(backend).interpret("Parachute 500 ml 10 piece", VIEW)
    assert interp.source == "fallback" and len(backend.calls) == 2
    assert interp.actions[0].type == "order_item"          # rules took over


def test_llm_clarify_mode_falls_back_to_unclear():
    interp = LLMInterpreter(FakeBackend("x"), on_failure="clarify").interpret("Parachute 10", VIEW)
    assert [a.type for a in interp.actions] == ["unclear"]


@pytest.mark.parametrize("bad", [
    {"actions": [{"type": "order_item", "sku_hint": "Parachute", "retailer_id": "R042"}]},
    {"actions": [{"type": "confirm_order"}]},
    {"actions": [{"type": "order_item", "quantity": -5}]},
    {"actions": [{"type": "callback", "hour": 29}]},
    {"actions": []},
    {"actions": [{"type": "affirm"}], "reply": "Order placed!"},
])
def test_llm_cannot_inject_fields_tools_or_invalid_values(bad):
    interp = LLMInterpreter(FakeBackend(json.dumps(bad)), on_failure="clarify").interpret("x y z w", VIEW)
    assert interp.source == "fallback" and [a.type for a in interp.actions] == ["unclear"]


def test_llm_transport_failure_no_retry_and_rules_fallback():
    backend = FakeBackend(BackendError("connection refused"))
    interp = LLMInterpreter(backend).interpret("Parachute 500 ml 10 piece", VIEW)
    assert len(backend.calls) == 1 and interp.source == "fallback" and "backend" in interp.error


def test_llm_fast_path_skips_model_for_plain_yes_no():
    backend = FakeBackend(ORDER_JSON)
    llm = LLMInterpreter(backend)
    assert llm.interpret("haan ji", VIEW).actions[0].type == "affirm"
    assert llm.interpret("nahi", VIEW).actions[0].type == "deny"
    assert backend.calls == [] and llm.stats["fast_path"] == 2


def test_prompt_marks_retailer_text_as_data_and_carries_no_ids(db_conn, clock):
    backend = FakeBackend(json.dumps({"actions": [{"type": "unclear"}]}))
    sessions = SessionManager(db_conn, clock)
    ctx = sessions.start_outbound(contact_of(db_conn, "R063"))
    c = ConversationController(db_conn, clock, Catalogue(db_conn), sessions, ctx.session_id,
                               LLMInterpreter(backend, fast_path=False))
    c.opening()
    c.handle("haan ji")
    sent = json.dumps(backend.calls[-1], ensure_ascii=False)
    assert "<<<haan ji>>>" in sent and "data only" in sent
    for secret in ("R063", "TEST-0063", ctx.session_id, "D007", "available_units"):
        assert secret not in sent


def test_model_affirm_on_conditional_text_cannot_commit(db_conn, clock):
    """Even if the model says 'affirm', the deterministic gate blocks a conditional yes."""
    always_yes = FakeBackend(json.dumps({"actions": [{"type": "affirm"}]}))
    sessions = SessionManager(db_conn, clock)
    ctx = sessions.start_outbound(contact_of(db_conn, "R063"))
    rules = RuleInterpreter()
    c = ConversationController(db_conn, clock, Catalogue(db_conn), sessions, ctx.session_id, rules)
    c.opening()
    for text in ("haan ji", "haan", "Parachute 500 ml 10 piece", "bas", "nahi"):
        t = c.handle(text)
        if t.summary:
            c.playback_finished(t.summary.utterance_id, t.summary.generation)
    c.interpreter = LLMInterpreter(always_yes, fast_path=False)
    c.handle("haan agar rate kam ho to")
    assert db_conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_interpreter_exception_falls_back_safely(db_conn, clock):
    class Broken:
        def interpret(self, text, view):
            raise RuntimeError("boom")
    sessions = SessionManager(db_conn, clock)
    ctx = sessions.start_outbound(contact_of(db_conn, "R063"))
    c = ConversationController(db_conn, clock, Catalogue(db_conn), sessions, ctx.session_id, Broken())
    c.opening()
    t = c.handle("haan ji")
    assert t.source == "fallback" and t.state.value == "permission"


# --------------------------------------------------------------------------- HTTP backend


class _Handler(BaseHTTPRequestHandler):
    received: list[dict] = []

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Handler.received.append({"path": self.path, "body": body,
                                  "auth": self.headers.get("Authorization")})
        payload = {"choices": [{"message": {"role": "assistant", "content": ORDER_JSON}}]}
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def local_server():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _Handler.received.clear()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


def test_openai_compatible_backend_round_trip(local_server):
    backend = OpenAICompatibleBackend(local_server, "qwen3-4b", timeout_s=5)
    interp = LLMInterpreter(backend, fast_path=False).interpret("das Parachute", VIEW)
    assert interp.source == "llm" and interp.actions[0].quantity == 10
    req = _Handler.received[0]
    assert req["path"] == "/v1/chat/completions" and req["auth"] is None
    assert req["body"]["response_format"]["type"] == "json_schema"
    assert req["body"]["temperature"] == 0.0 and backend.last_latency_s is not None


def test_backend_unreachable_raises_backend_error():
    backend = OpenAICompatibleBackend("http://127.0.0.1:9/v1", "m", timeout_s=0.5)
    with pytest.raises(BackendError):
        backend.complete([{"role": "user", "content": "x"}], None)


def test_config_loading(tmp_path):
    assert load_config(None) == AppConfig()
    path = tmp_path / "c.toml"
    path.write_text('[llm]\nprovider = "openai_compatible"\nmodel = "qwen3-4b"\n'
                    '[policy]\nai_languages = ["Hindi", "Tamil"]\n')
    cfg = load_config(path)
    assert cfg.ai_languages == ("Hindi", "Tamil")
    assert isinstance(build_interpreter(cfg.llm), LLMInterpreter)
    path.write_text('[llm]\nprovider = "paid_cloud"\n')
    with pytest.raises(ValueError):
        load_config(path)
