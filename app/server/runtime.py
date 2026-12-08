"""Demo runtime behind the web server (plan V5 §4.1, §8.3).

Owns the SQLite connection, simulation clock, voice providers and the *one* active call.
Every operation runs on a single worker thread (see ``app.server.main``), so calls, REST
reads and the admin reset never interleave; models are loaded once at start-up.

Identity is server-side: an outbound call is started from a retailer the scheduler deems
eligible right now; an inbound call from a simulated account token. Nothing said in the call
can switch the session (the controller's services are bound to the session id).
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.business.catalogue import Catalogue
from app.business.errors import BusinessError
from app.business.sessions import SessionManager, audit
from app.clock import IST, SimClock
from app.config import AppConfig, build_interpreter
from app.conversation.controller import ConversationController, Turn
from app.domain.money import format_inr
from app.scheduling.policy import ContactPolicy
from app.scheduling.scheduler import Scheduler
from app.voice.audio import from_wav
from app.voice.pipeline import LatencyLog, VoiceSession, VoiceTurn
from app.voice.stt import ConfidencePolicy

MAX_UTTERANCE_S = 30.0          # push-to-talk longer than this is refused, not transcribed
MAX_UTTERANCE_BYTES = 4_000_000


class CallError(Exception):
    """A request the demo refuses (busy line, ineligible call, bad audio): shown to the user."""


@dataclass
class ActiveCall:
    call_id: str
    session_id: str
    mode: str
    retailer_id: str
    controller: ConversationController
    voice: VoiceSession
    turns: int = 0


@dataclass
class TurnPayload:
    """What the socket sends: one JSON header, then one WAV per spoken segment."""

    header: dict
    audio: list[bytes] = field(default_factory=list)


def open_runtime_db(source: Path, runtime: Path | None, *, fresh: bool) -> sqlite3.Connection:
    """Runtime DB = a copy of the imported DB. ``runtime=None`` keeps it in memory (tests)."""
    if runtime is not None and runtime.resolve() == source.resolve():
        raise ValueError("the runtime database must not be the imported source database")
    if runtime is None:
        conn = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        fresh = True
    else:
        runtime.parent.mkdir(parents=True, exist_ok=True)
        fresh = fresh or not runtime.exists()
        conn = sqlite3.connect(str(runtime), isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if fresh:
        _copy_into(source, conn)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _copy_into(source: Path, conn: sqlite3.Connection) -> None:
    if not source.is_file():
        raise FileNotFoundError(f"imported database not found: {source} (run scripts/import_workbook.py)")
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        src.backup(conn)
    finally:
        src.close()


class DemoRuntime:
    def __init__(self, conn: sqlite3.Connection, config: AppConfig, *, source_db: Path,
                 clock: SimClock | None = None, stt=None, tts=None,
                 confidence: ConfidencePolicy | None = None, interpreter=None):
        self.conn = conn
        self.config = config
        self.source_db = source_db
        self.clock = clock or SimClock()
        self.stt = stt                    # None -> voice input unavailable (typed input only)
        self.tts = tts
        self.confidence = confidence or ConfidencePolicy()
        self.interpreter = interpreter or build_interpreter(config.llm)
        self.policy = ContactPolicy(ai_languages=frozenset(config.ai_languages))
        self.call: ActiveCall | None = None
        self.latency = LatencyLog()       # all audio turns since start-up / reset

    # ------------------------------------------------------------------ status

    def status(self) -> dict:
        return {
            "sim_time": self.clock.iso(),
            "voice_input": self.stt is not None,
            "stt": getattr(self.stt, "name", None),
            "tts": getattr(self.tts, "name", None),
            "interpreter": getattr(self.interpreter, "name", type(self.interpreter).__name__),
            "llm_provider": self.config.llm.provider,
            "llm_model": self.config.llm.model if self.config.llm.provider != "rules" else None,
            "ai_languages": list(self.config.ai_languages),
            "llm_fallbacks": self._llm_fallbacks(),
            "active_call": self._call_info(),
        }

    def _llm_fallbacks(self) -> int:
        """Turns where the configured LLM failed and the rule interpreter answered instead."""
        return int(getattr(self.interpreter, "stats", {}).get("fallbacks", 0))

    def _call_info(self) -> dict | None:
        if self.call is None:
            return None
        c = self.call
        return {"call_id": c.call_id, "mode": c.mode, "retailer_id": c.retailer_id,
                "state": c.controller.state.value}

    def plan(self) -> dict:
        plan = Scheduler(self.conn, self.clock, self.policy).plan()
        brief = lambda e: {"retailer_id": e.retailer_id, "name": e.retailer_name,  # noqa: E731
                           "language": e.language, "route": e.route.value,
                           "reasons": [r.value for r in e.reasons], "urgency": round(e.urgency, 2),
                           "callback_at": e.callback_at, "explanation": e.explanation}
        return {"as_of": plan.as_of, "queue": [brief(e) for e in plan.queue],
                "human_queue": [brief(e) for e in plan.human_queue],
                "waiting": [brief(e) for e in plan.waiting],
                "blocked": [brief(e) for e in plan.blocked]}

    def accounts(self) -> list[dict]:
        """Simulated retailer accounts for inbound calls (demo authentication, not production)."""
        rows = self.conn.execute(
            "SELECT retailer_id, name, city, preferred_language, contact_id FROM retailers "
            "ORDER BY retailer_id").fetchall()
        return [{"retailer_id": r["retailer_id"], "name": r["name"], "city": r["city"],
                 "language": r["preferred_language"], "account_token": r["contact_id"]} for r in rows]

    # ------------------------------------------------------------------ admin

    def set_time(self, iso: str) -> None:
        if self.call is not None:
            raise CallError("end the active call before changing the simulated time")
        try:
            at = datetime.fromisoformat(iso)
        except ValueError as exc:
            raise CallError(f"invalid time {iso!r}") from exc
        self.clock.set(at if at.tzinfo else at.replace(tzinfo=IST))

    def reset(self) -> None:
        """Demo admin reset: restore the imported data (orders, callbacks, sessions cleared)."""
        if self.call is not None:
            self.hangup("admin_reset")
        _copy_into(self.source_db, self.conn)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.latency = LatencyLog()

    # ------------------------------------------------------------------ calls

    def start_call(self, mode: str, *, retailer_id: str | None = None,
                   account_token: str | None = None) -> TurnPayload:
        if self.call is not None:
            raise CallError("a call is already in progress (one active call in this demo)")
        sessions = SessionManager(self.conn, self.clock)
        try:
            if mode == "outbound":
                if not retailer_id:
                    raise CallError("choose a retailer from the call queue")
                ctx = Scheduler(self.conn, self.clock, self.policy).start_call(retailer_id, sessions)
            elif mode == "inbound":
                if not account_token:
                    raise CallError("choose a retailer account")
                ctx = sessions.start_inbound(account_token)
            else:
                raise CallError(f"unknown call mode {mode!r}")
        except BusinessError as exc:
            raise CallError(f"call not started: {exc}") from exc
        controller = ConversationController(self.conn, self.clock, Catalogue(self.conn), sessions,
                                            ctx.session_id, self.interpreter)
        voice = VoiceSession(controller, self.stt, self.tts, confidence=self.confidence,
                             log=LatencyLog())
        self.call = ActiveCall(uuid.uuid4().hex[:12], ctx.session_id, ctx.mode, ctx.retailer_id,
                               controller, voice)
        return self._payload(voice.start(), kind="opening")

    def _require_call(self, call_id: str | None = None) -> ActiveCall:
        if self.call is None or (call_id is not None and call_id != self.call.call_id):
            raise CallError("no active call")
        return self.call

    def on_audio(self, wav: bytes) -> TurnPayload:
        call = self._require_call()
        if self.stt is None:
            raise CallError("voice input is not available on this server: type instead")
        if len(wav) > MAX_UTTERANCE_BYTES:
            raise CallError("utterance too long: release the talk button sooner")
        try:
            audio = from_wav(wav)
        except Exception as exc:  # malformed upload: refuse, never guess
            raise CallError(f"could not read the audio ({exc})") from exc
        if audio.duration_s > MAX_UTTERANCE_S:
            raise CallError("utterance too long: release the talk button sooner")
        voice_turn = call.voice.on_audio(audio)
        self.latency.add(call.voice.log.rows[-1])
        return self._payload(voice_turn, kind="audio")

    def on_text(self, text: str) -> TurnPayload:
        call = self._require_call()
        text = text.strip()[:500]
        if not text:
            raise CallError("empty message")
        return self._payload(call.voice.on_text(text), kind="text")

    def playback_finished(self, utterance_id: str, generation: int) -> TurnPayload:
        call = self._require_call()
        return self._payload(call.voice.on_playback_finished(utterance_id, int(generation)),
                             kind="playback_finished")

    def playback_cancelled(self, utterance_id: str, generation: int) -> TurnPayload:
        call = self._require_call()
        return self._payload(call.voice.on_playback_cancelled(utterance_id, int(generation)),
                             kind="playback_cancelled")

    def hangup(self, reason: str = "client_hangup") -> dict:
        """End the active call (button, disconnect or reset). Safe to call twice."""
        if self.call is None:
            return {"outcome": None}
        call = self.call
        turn = call.controller.hangup(reason)
        if reason == "disconnect":
            audit(self.conn, self.clock, call.session_id, "client", "disconnect")
        self.call = None
        return {"outcome": turn.outcome, "latency": call.voice.log.summary()}

    def finish_if_closed(self) -> dict | None:
        """After a turn that closed the call: release the line, return the end summary."""
        if self.call is not None and self.call.controller.closed:
            call, self.call = self.call, None
            return {"outcome": call.controller.outcome, "latency": call.voice.log.summary()}
        return None

    # ------------------------------------------------------------------ payloads

    def _payload(self, vt: VoiceTurn, *, kind: str) -> TurnPayload:
        call = self.call
        assert call is not None
        call.turns += 1
        turn: Turn = vt.turn
        header = {
            "type": "turn", "kind": kind, "call_id": call.call_id, "turn": call.turns,
            "reply": turn.reply, "state": turn.state.value, "language": turn.language,
            "transcript": vt.transcript.text if vt.transcript else None,
            "stt_problem": vt.stt_problem,
            "cart": _cart_view(turn.cart),
            "summary": turn.summary.model_dump() if turn.summary else None,
            "events": list(turn.events), "actions": list(turn.actions),
            "interpreter": turn.source, "llm_fallbacks": self._llm_fallbacks(),
            "ended": turn.ended, "outcome": turn.outcome,
            "timings": {k: (round(v, 3) if isinstance(v, float) else v)
                        for k, v in vt.timings.items()},
            "segments": [{"text": s.spoken_text, "duration_s": round(s.audio.duration_s, 2)}
                         for s in vt.segments],
        }
        return TurnPayload(header, [s.audio.to_wav() for s in vt.segments])

    # ------------------------------------------------------------------ operator view

    def operator(self, limit: int = 20) -> dict:
        q = lambda sql, *a: [dict(r) for r in self.conn.execute(sql, a).fetchall()]  # noqa: E731
        orders = q("SELECT o.order_id, o.retailer_id, r.name AS retailer, o.total_paise, "
                   "o.confirmed_at, o.assent_text, o.cart_version FROM orders o "
                   "JOIN retailers r USING (retailer_id) ORDER BY o.confirmed_at DESC, o.rowid DESC "
                   "LIMIT ?", limit)
        for o in orders:
            o["total"] = format_inr(o.pop("total_paise"))
            o["lines"] = [
                {"sku_id": l["sku_id"], "name": f"{l['product_name']} {l['pack_size']}",
                 "quantity": l["quantity"], "line_total": format_inr(l["line_total_paise"])}
                for l in self.conn.execute(
                    "SELECT ol.sku_id, p.product_name, p.pack_size, ol.quantity, ol.line_total_paise "
                    "FROM order_lines ol JOIN products p USING (sku_id) WHERE ol.order_id = ? "
                    "ORDER BY p.sku_id", (o["order_id"],))]
        return {
            "sim_time": self.clock.iso(),
            "sessions": q("SELECT s.session_id, s.mode, s.retailer_id, r.name AS retailer, s.language, "
                          "s.state, s.outcome, s.created_at, s.closed_at FROM sessions s "
                          "LEFT JOIN retailers r USING (retailer_id) WHERE s.role = 'retailer' "
                          "ORDER BY s.created_at DESC, s.rowid DESC LIMIT ?", limit),
            "orders": orders,
            "outbox_pending": self.conn.execute(
                "SELECT COUNT(*) FROM distributor_outbox WHERE exported_at IS NULL").fetchone()[0],
            "callbacks": q("SELECT c.callback_id, c.retailer_id, r.name AS retailer, c.scheduled_at, "
                           "c.status, c.note FROM callbacks c JOIN retailers r USING (retailer_id) "
                           "ORDER BY c.created_at DESC, c.rowid DESC LIMIT ?", limit),
            "complaints": q("SELECT complaint_id, retailer_id, category, description, status, "
                            "created_at FROM complaints ORDER BY created_at DESC, rowid DESC LIMIT ?",
                            limit),
            "escalations": q("SELECT escalation_id, retailer_id, reason, summary, status, created_at "
                             "FROM escalations ORDER BY created_at DESC, rowid DESC LIMIT ?", limit),
            "insights": q("SELECT retailer_id, kind, sku_id, text, created_at FROM insights "
                          "ORDER BY insight_id DESC LIMIT ?", limit),
            "do_not_call": q("SELECT r.retailer_id, r.name FROM retailer_preferences p "
                             "JOIN retailers r USING (retailer_id) WHERE p.do_not_call = 1 "
                             "ORDER BY r.retailer_id"),
            "audit": q("SELECT at, session_id, kind, action, detail FROM audit_events "
                       "ORDER BY event_id DESC LIMIT ?", limit),
            "latency": self.latency.summary(),
        }

    def transcript(self, session_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT seq, speaker, text, at FROM conversation_turns WHERE session_id = ? ORDER BY seq",
            (session_id,)).fetchall()
        if not rows and self.conn.execute("SELECT 1 FROM sessions WHERE session_id = ?",
                                          (session_id,)).fetchone() is None:
            raise CallError("unknown session")
        return [dict(r) for r in rows]


def _cart_view(cart) -> dict | None:
    if cart is None:
        return None
    return {"version": cart.version, "total": format_inr(cart.total_paise),
            "lines": [{"sku_id": l.sku_id, "name": l.display_name, "quantity": l.quantity,
                       "unit_price": format_inr(l.unit_price_paise),
                       "line_total": format_inr(l.line_total_paise)} for l in cart.lines]}
