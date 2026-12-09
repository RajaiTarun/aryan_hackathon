"""Text conversation controller (plan V5 §8.3-§8.5). One instance per active call.

The interpreter proposes typed actions; this controller decides. It owns the call state
machine, pending clarifications and the confirmation gate, and executes everything through
the session-scoped services, which re-check identity, stock and price themselves.

States: greeting -> permission -> discovery <-> summary_playing -> awaiting_confirmation
-> closed. Inbound calls start in discovery, verified, with no sales pitch.

Safety rules enforced here (in addition to the services):
- A commit needs: a finished summary for the current cart version, state
  awaiting_confirmation, an affirm from the interpreter, no edit in the same turn, and
  ``is_explicit_assent`` on the raw text (deterministic, model-independent).
- Any utterance during summary playback is a barge-in: the summary is cancelled and a bare
  "yes" leads to a fresh full summary, never to a commit.
- Ambiguous product, pack, unit or quantity -> a clarifying question, never a guess.
- Complaints, human requests and do-not-call take priority over selling.
"""

from __future__ import annotations

import json
import math
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict

from app.business.catalogue import Catalogue
from app.business.errors import BusinessError, IdentityNotVerified
from app.business.orders import CartService
from app.business.outcomes import InvalidOutcome, OutcomeService
from app.business.sessions import SessionManager, audit
from app.business.units import volume_options
from app.catalogue.resolver import describe_pack, parse_phrase
from app.clock import SimClock
from app.conversation.actions import ActionProposal, DialogueView, Interpretation
from app.conversation.rules import (
    RuleInterpreter,
    asks_about_other_retailer,
    detect_language,
    is_explicit_assent,
    tokens,
)
from app.conversation.templates import SUPPORTED, money, say, when
from app.domain.models import (
    Cart,
    ConfirmOutcome,
    EditOutcome,
    EditResult,
    PlaybackOutcome,
    QuoteIssue,
    ResolveStatus,
    StockStatus,
    SummaryStatus,
)
from app.recommendation.policy import Kind, ReasonCode, RecommendationService
from app.scheduling.policy import CallbackRequest, propose_callback_times


class ConvState(str, Enum):
    GREETING = "greeting"
    PERMISSION = "permission"
    DISCOVERY = "discovery"
    SUMMARY_PLAYING = "summary_playing"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    CLOSED = "closed"


class SummaryToken(BaseModel):
    """What the client must echo in playback_finished / playback_cancelled."""

    model_config = ConfigDict(frozen=True)
    utterance_id: str
    generation: int
    cart_version: int


class Turn(BaseModel):
    model_config = ConfigDict(frozen=True)
    reply: str
    language: str
    state: ConvState
    cart: Cart | None = None
    summary: SummaryToken | None = None   # present -> play this reply as the order summary
    actions: list[str] = []
    events: list[str] = []
    ended: bool = False
    outcome: str | None = None
    source: str = ""


@dataclass
class Pending:
    kind: str  # choose_sku | quantity | proposal | alternative | pitch | cross_sell |
    #            callback_when | callback_choice | discount_review
    sku_id: str | None = None
    candidates: list[str] = field(default_factory=list)
    phrase: str = ""
    quantity: int | None = None
    mode: str = "order_item"
    unit: str | None = None
    lines: list[tuple[str, int]] = field(default_factory=list)
    options: list[datetime] = field(default_factory=list)


EDIT_TYPES = {"order_item", "add_item", "remove_item"}
NEEDS_IDENTITY = {"order_item", "add_item", "remove_item", "vague_quantity", "finish_order",
                  "ask_price", "ask_stock", "ask_recommendation", "callback", "busy", "complaint",
                  "human_request", "discount_request", "market_insight"}
KEEPS_PENDING = {"unclear", "smalltalk", "switch_language", "ask_price", "ask_stock",
                 "market_insight", "affirm", "deny", "callback", "order_item", "add_item",
                 "remove_item", "finish_order", "decline", "vague_quantity"}
MAX_FAILED_CLARIFICATIONS = 2


class ConversationController:
    def __init__(self, conn: sqlite3.Connection, clock: SimClock, catalogue: Catalogue,
                 sessions: SessionManager, session_id: str, interpreter=None):
        ctx = sessions.get(session_id)
        if ctx.role != "retailer":
            raise BusinessError("the conversation controller serves retailer sessions only")
        self._conn, self._clock, self._catalogue, self._sessions = conn, clock, catalogue, sessions
        self.session_id = session_id
        self.cart = CartService(conn, clock, catalogue, session_id)
        self.outcomes = OutcomeService(conn, clock, catalogue, session_id)
        self.recs = RecommendationService(conn, clock, catalogue, session_id)
        self.interpreter = interpreter or RuleInterpreter()
        self._fallback = RuleInterpreter()
        self.mode = ctx.mode
        self.language = ctx.language
        self._other_names = _other_shop_names(conn, ctx.retailer_id)
        self.state = ConvState.GREETING if ctx.mode == "outbound_sales" else ConvState.DISCOVERY
        self.pending: Pending | None = None
        self.summary: SummaryToken | None = None
        self.outcome: str | None = None
        self.focus: str | None = None
        self.offered: dict[str, int | None] = {}   # sku -> units last pitched (for "yes"/"only X")
        self.cross_offered = False
        self.complaint_in_call = False
        self.confirm_cycle = False      # a summary has been read this call: edits re-summarise
        self.interrupted = False        # last summary was cancelled/barged into
        self.failures = 0
        self.deferred: list[ActionProposal] = []
        self.last_agent_text = ""
        self._last_cart: Cart | None = None
        self._seq = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM conversation_turns "
                                 "WHERE session_id = ?", (session_id,)).fetchone()[0]
        self._reset_turn()

    # ================================================================== public API

    @property
    def closed(self) -> bool:
        return self.state == ConvState.CLOSED

    def opening(self) -> Turn:
        self._reset_turn()
        name = self.cart.greeting_info().retailer_name
        self._say("greet_outbound" if self.state == ConvState.GREETING else "greet_inbound", name=name)
        return self._emit()

    def handle(self, text: str) -> Turn:
        return self._handle(text, None)

    def handle_unclear(self, reason: str) -> Turn:
        """Speech that STT could not transcribe confidently (CS18): ask to repeat, never guess.

        Counts towards the two-failure escalation exactly like an unclear typed turn.
        """
        forced = Interpretation(actions=[ActionProposal(type="unclear")], source="stt_gate",
                                error=reason)
        return self._handle(f"[unclear audio: {reason}]", forced)

    def _handle(self, text: str, forced: Interpretation | None) -> Turn:
        self._reset_turn()
        if self.closed:
            self._say("closed")
            return self._emit(log=False)
        self._log("retailer" if forced is None else "system", text)
        # Privacy guard: questions about other shops are refused here, deterministically,
        # whatever an interpreter would make of them (no other shop's data is reachable
        # anyway; this makes the refusal explicit).
        guarded = forced is None and asks_about_other_retailer(text, self._other_names)
        if guarded:
            interp = Interpretation(language=detect_language(text), source="privacy_guard")
        else:
            interp = forced or self._interpret(text)
        self._source = interp.source
        self._text = text

        if self.state == ConvState.SUMMARY_PLAYING:      # barge-in cancels the read-back
            self._cancel_summary("barge_in")

        explicit_switch = any(a.type == "switch_language" for a in interp.actions)
        if (not explicit_switch and interp.language in SUPPORTED and interp.language != self.language
                and len(tokens(text)) >= 3):
            self._set_language(interp.language)

        if guarded:
            audit(self._conn, self._clock, self.session_id, "privacy_refusal",
                  "other_retailer_request")
            self._events.append("privacy_refusal")
            self._say("privacy_refusal")
            cart = self._cart()
            if cart and cart.lines and not self.closed:
                self._say("anything_else")
            self._finish_turn()
            return self._emit()

        self._has_edit = any(a.type in EDIT_TYPES for a in interp.actions)
        for action in self._prioritise(interp.actions):
            if self.closed:
                break
            self._actions.append(action.type)
            self._run(action)
        self._finish_turn()
        return self._emit()

    def playback_finished(self, utterance_id: str, generation: int) -> Turn:
        """Client event: the whole summary audio played to its natural end."""
        self._reset_turn()
        token = self.summary
        if self.closed or token is None or self.state != ConvState.SUMMARY_PLAYING \
                or token.utterance_id != utterance_id or token.generation != generation:
            self._events.append("playback_finished_ignored")
            return self._emit(log=False)
        result = self.cart.playback_finished(utterance_id, generation)
        if result.outcome == PlaybackOutcome.ACCEPTED:
            self._set_state(ConvState.AWAITING_CONFIRMATION)
            self._events.append("summary_finished")
            return self._emit(log=False)
        self._events.append(f"playback_rejected:{result.reason}")
        self.summary = None
        self._set_state(ConvState.DISCOVERY)
        self._summarize()
        return self._emit()

    def playback_cancelled(self, utterance_id: str, generation: int) -> Turn:
        """Client event: stop button, interruption or disconnect during the summary."""
        self._reset_turn()
        if self.summary and self.summary.utterance_id == utterance_id \
                and self.summary.generation == generation and not self.closed:
            self._cancel_summary("client_cancel")
        return self._emit(log=False)

    def hangup(self, reason: str = "client_hangup") -> Turn:
        """The retailer ended the call (hang-up button or disconnect).

        A summary still playing is cancelled first, so a late ``playback_finished`` or "yes"
        can never commit. The call closes without an order (or as a recorded complaint).
        """
        self._reset_turn()
        if self.closed:
            return self._emit(log=False)
        if self.summary is not None:
            self._cancel_summary(reason)
        self._log("system", f"[call ended by retailer: {reason}]")
        self._close("no_order")
        return self._emit(log=False)

    def view(self) -> DialogueView:
        cart = self._cart()
        options = []
        if self.pending:
            skus = self.pending.candidates or [s for s, _ in self.pending.lines] or \
                ([self.pending.sku_id] if self.pending.sku_id else [])
            options = [self._name(s) for s in skus]
        return DialogueView(
            state=self.state.value, language=self.language, last_agent_text=self.last_agent_text,
            pending=self.pending.kind if self.pending else None, options=options,
            cart=[f"{line.display_name} x {line.quantity}" for line in cart.lines] if cart else [])

    # ================================================================== turn plumbing

    def _reset_turn(self) -> None:
        self._out: list[str] = []
        self._events: list[str] = []
        self._actions: list[str] = []
        self._edited = False
        self._want_summary = False
        self._deny_summary = False
        self._turn_failed = False
        self._has_edit = False
        self._emit_summary: SummaryToken | None = None
        self._source = ""
        self._text = ""
        self._permission_prompt = False

    def _interpret(self, text: str) -> Interpretation:
        try:
            return self.interpreter.interpret(text, self.view())
        except Exception as exc:  # never let an interpreter failure create or lose state
            audit(self._conn, self._clock, self.session_id, "interpreter_error",
                  type(exc).__name__, str(exc)[:200])
            interp = self._fallback.interpret(text, self.view())
            return interp.model_copy(update={"source": "fallback", "error": type(exc).__name__})

    def _prioritise(self, actions: list[ActionProposal]) -> list[ActionProposal]:
        early_yes_no = self.state in (ConvState.GREETING, ConvState.PERMISSION)

        def rank(item):
            index, a = item
            order = {"switch_language": 0, "do_not_call": 1, "wrong_party": 2, "complaint": 4,
                     "human_request": 4, "market_insight": 4, "decline": 7, "no_need": 7,
                     "busy": 7, "callback": 7, "finish_order": 9}
            if a.type in ("affirm", "deny") and early_yes_no:
                return (3, index)
            return (order.get(a.type, 5), index)

        return [a for _, a in sorted(enumerate(actions), key=rank)]

    def _run(self, a: ActionProposal) -> None:
        if a.type not in KEEPS_PENDING:
            self.pending = None
        if a.type in NEEDS_IDENTITY and not self._verified():
            self.deferred.append(a)
            return
        if a.type in NEEDS_IDENTITY and self.state == ConvState.PERMISSION:
            self._set_state(ConvState.DISCOVERY)   # engaging directly implies permission
        handler = getattr(self, f"_do_{a.type}")
        try:
            handler(a)
        except IdentityNotVerified:
            self.deferred.append(a)
        except InvalidOutcome as exc:
            self._events.append(f"invalid:{exc}")
            self._say("unclear")

    def _finish_turn(self) -> None:
        if self.closed:
            return
        if self._permission_prompt and self.state == ConvState.PERMISSION and self.pending is None:
            self._say("ask_permission")
        if self.deferred and not self._verified() and self.state == ConvState.GREETING:
            self._say("confirm_identity_first", name=self.cart.greeting_info().retailer_name)
        elif self.pending is None:
            if self._edited and self.confirm_cycle and not self._want_summary:
                self._out = [o for o in self._out if o]  # keep acks short; summary follows
                self._want_summary = True
            if self._want_summary:
                self._summarize()
            elif self._deny_summary:
                self._say("what_to_change")
        if self._turn_failed:
            self.failures += 1
            if self.failures >= MAX_FAILED_CLARIFICATIONS:
                self._out = []
                if self._verified():
                    ticket = self.outcomes.record_escalation(
                        "clarification_failed", "two consecutive failed clarifications")
                    self._events.append(f"escalation:{ticket.ticket_id}")
                    self._say("clarify_failed")
                    self._close("escalated")
                else:
                    self._say("unclear_close")
                    self._close("failed")
                return
        elif self._actions:
            self.failures = 0
        if not self._out and not self.closed:
            self._followup()
        elif self._out and not self._out[-1].rstrip().endswith("?") and not self.closed \
                and self._emit_summary is None and self.pending is None:
            self._followup()

    def _followup(self) -> None:
        if self.state in (ConvState.GREETING, ConvState.PERMISSION):
            return
        cart = self._cart()
        self._say("anything_else" if cart and cart.lines else "pitch_none")

    def _emit(self, *, log: bool = True) -> Turn:
        reply = " ".join(o.strip() for o in self._out if o.strip())
        if reply:
            self.last_agent_text = reply
            if log:
                self._log("agent", reply, {"summary": bool(self._emit_summary),
                                           "events": self._events})
        return Turn(reply=reply, language=self.language, state=self.state, cart=self._cart(),
                    summary=self._emit_summary, actions=self._actions, events=self._events,
                    ended=self.closed, outcome=self.outcome, source=self._source)

    def _log(self, speaker: str, text: str, meta: dict | None = None) -> None:
        self._seq += 1
        self._conn.execute(
            "INSERT INTO conversation_turns (session_id, seq, speaker, text, meta_json, at) "
            "VALUES (?,?,?,?,?,?)", (self.session_id, self._seq, speaker, text[:1000],
                                     json.dumps(meta or {}, ensure_ascii=False), self._clock.iso()))

    # ------------------------------------------------------------------ helpers

    def _say(self, key: str, **kw) -> None:
        self._out.append(say(key, self.language, **kw))

    def _verified(self) -> bool:
        return self._sessions.get(self.session_id).identity_verified

    def _cart(self) -> Cart | None:
        if self.closed:
            # The session is closed: scoped reads are (correctly) refused and audited as
            # access_denied, so show the last cart read while open (none for a wrong party).
            return None if self.outcome == "wrong_party" else self._last_cart
        try:
            cart = self.cart.cart() if self._verified() else None
        except BusinessError:
            return None
        self._last_cart = cart
        return cart

    def _name(self, sku: str) -> str:
        return self._catalogue.get(sku).display_name

    def _set_state(self, state: ConvState) -> None:
        self.state = state
        if state != ConvState.CLOSED:
            self._sessions.set_state(self.session_id, state.value)

    def _set_language(self, language: str) -> None:
        self.language = language
        self._sessions.set_language(self.session_id, language)
        self._events.append(f"language:{language}")

    def _close(self, outcome: str) -> None:
        if outcome in ("refused", "no_order", "completed") and self.complaint_in_call:
            outcome = "complaint_recorded"
        self._sessions.close(self.session_id, outcome)
        self.state = ConvState.CLOSED
        self.outcome = outcome
        self.pending = None
        self._events.append(f"closed:{outcome}")

    def _cancel_summary(self, why: str) -> None:
        if self.summary:
            self.cart.playback_cancelled(self.summary.utterance_id, self.summary.generation)
            self._events.append(f"summary_cancelled:{why}")
        self.summary = None
        self.interrupted = True
        self._set_state(ConvState.DISCOVERY)

    def _last_qty(self, sku: str) -> int | None:
        for h in self.cart.history():
            if h.sku_id == sku:
                return h.last_qty
        return None

    # ================================================================== identity / permission

    def _do_affirm(self, a: ActionProposal) -> None:
        if self.pending:
            return self._pending_affirm()
        if self.state == ConvState.GREETING:
            return self._verify()
        if self.state == ConvState.PERMISSION:
            self._set_state(ConvState.DISCOVERY)
            return self._pitch()
        if self.state == ConvState.AWAITING_CONFIRMATION:
            if self._has_edit:
                return  # correction + "yes" in one turn: edit first, discard the assent
            if not is_explicit_assent(self._text):
                return self._say("explicit_yes")
            return self._confirm()
        if self.interrupted and self.confirm_cycle:
            self._say("hear_full_summary")   # early "yes" during playback is never a commit
            self._want_summary = True
            return
        # Otherwise a bare "yes" needs no reply of its own; _finish_turn adds the follow-up.

    def _verify(self) -> None:
        self._sessions.confirm_identity(self.session_id)
        self._events.append("identity_verified")
        if self.deferred:
            self._set_state(ConvState.DISCOVERY)
            deferred, self.deferred = self.deferred, []
            for action in deferred:
                if self.closed:
                    break
                self._run(action)
            return
        self._set_state(ConvState.PERMISSION)
        self._permission_prompt = True  # asked at end of turn unless the turn moved on

    def _do_deny(self, a: ActionProposal) -> None:
        if self.pending:
            return self._pending_deny()
        if self.state == ConvState.GREETING:
            return self._do_wrong_party(a)
        if self.state == ConvState.PERMISSION:
            self._set_state(ConvState.DISCOVERY)
            self.pending = Pending("callback_when")
            return self._say("ask_callback_time")
        if self.state == ConvState.AWAITING_CONFIRMATION:
            self._cancel_summary("retailer_said_no")
            self._deny_summary = True
            return
        if self._has_edit:
            return  # "nahi, 15 kar do": the no marks a correction; the edit follows
        cart = self._cart()
        if self.last_agent_text.endswith(say("anything_else", self.language)) and cart and cart.lines:
            return self._do_finish_order(a)
        if not (cart and cart.lines) and not self._has_edit:
            self._say("empty_close")
            return self._close("no_order")
        self._say("what_needed")

    def _do_wrong_party(self, a: ActionProposal) -> None:
        self._sessions.mark_wrong_party(self.session_id)
        self.state = ConvState.CLOSED
        self.outcome = "wrong_party"
        self.deferred = []
        self._events.append("closed:wrong_party")
        self._say("wrong_party")

    def _do_do_not_call(self, a: ActionProposal) -> None:
        self.outcomes.update_do_not_call()
        self._events.append("do_not_call")
        self._say("dnc_close")
        self._close("do_not_call")

    def _do_switch_language(self, a: ActionProposal) -> None:
        if a.language in SUPPORTED:
            if a.language != self.language:
                self._set_language(a.language)
            return self._say("language_switched")
        if not self._verified():
            self.deferred.append(a)
            return
        ticket = self.outcomes.record_escalation("unsupported_language",
                                                 f"retailer asked to speak {a.language}")
        self._events.append(f"escalation:{ticket.ticket_id}")
        self._say("language_unsupported", language=a.language, ticket=ticket.ticket_id)

    def _do_smalltalk(self, a: ActionProposal) -> None:
        if self.state == ConvState.GREETING:
            self._say("confirm_identity_first", name=self.cart.greeting_info().retailer_name)

    def _do_unclear(self, a: ActionProposal) -> None:
        self._turn_failed = True
        self._say("unclear")

    # ================================================================== selling

    def _pitch(self) -> None:
        if self.complaint_in_call:
            return self._say("pitch_none")
        recs = self.recs.recommend()
        lines = [(r.sku_id, r.proposed_units) for r in recs.primary if r.proposed_units]
        if not lines:
            return self._say("pitch_none")
        for sku, _ in lines:
            self.recs.record_feedback(sku, "offered")
        self.offered = dict(lines)
        items = ", ".join(say("summary_line", self.language, product=self._name(s), qty=q,
                              total=money(q * self._catalogue.get(s).billing_price_paise))
                          for s, q in lines)
        self.pending = Pending("pitch", lines=lines)
        self._say("pitch", items=items)

    def _do_ask_recommendation(self, a: ActionProposal) -> None:
        self._pitch()

    def _offer_cross_sell(self) -> bool:
        self.cross_offered = True
        if self.mode != "outbound_sales" or self.complaint_in_call:
            return False
        rec = self.recs.recommend().cross_sell
        if rec is None:
            return False
        self.recs.record_feedback(rec.sku_id, "offered")
        why = "why_trade_up" if rec.kind == Kind.TRADE_UP else \
            "why_peers" if ReasonCode.POPULAR_SIMILAR_OUTLETS in rec.reason_codes else "why_new"
        self.offered = {rec.sku_id: None}
        self.pending = Pending("cross_sell", sku_id=rec.sku_id)
        self._say("cross_sell", product=rec.display_name, price=money(rec.unit_price_paise),
                  why=say(why, self.language))
        self._events.append(f"cross_sell_offered:{rec.sku_id}")
        return True

    def _do_finish_order(self, a: ActionProposal) -> None:
        if self.state == ConvState.AWAITING_CONFIRMATION:
            return self._do_affirm(a) if is_explicit_assent(self._text) else self._say("explicit_yes")
        if self.pending and self.pending.kind == "cross_sell":
            self._pending_deny()
            return
        self.pending = None
        cart = self._cart()
        if not cart or not cart.lines:
            self._say("empty_close")
            return self._close("no_order")
        if not self.cross_offered and self._offer_cross_sell():
            return
        self._want_summary = True

    # ------------------------------------------------------------------ items

    def _do_order_item(self, a: ActionProposal) -> None:
        self._item(a)

    _do_add_item = _do_order_item
    _do_remove_item = _do_order_item

    def _item(self, a: ActionProposal) -> None:
        pending = self.pending
        if pending and pending.kind == "quantity_needs_product" and a.sku_hint:
            a = a.model_copy(update={"quantity": a.quantity if a.quantity is not None
                                     else pending.quantity, "type": pending.mode})
        if a.sku_hint and pending and pending.kind not in ("choose_sku",):
            self.pending = pending = None
        if a.unit in ("litre", "ml", "kg", "g") and a.quantity:
            return self._volume_request(a)
        sku = self._target(a)
        if sku is None:
            return
        quantity = a.quantity
        if quantity is None and pending and pending.kind == "choose_sku":
            quantity, a = pending.quantity, a.model_copy(update={"type": pending.mode,
                                                                 "unit": a.unit or pending.unit})
        if pending and pending.kind == "quantity" and pending.sku_id == sku:
            a = a.model_copy(update={"type": pending.mode})
        self.pending = None

        if a.type == "remove_item":
            return self._after_edit(self.cart.remove_line(sku), sku)
        if a.unit == "box":
            self.pending = Pending("quantity", sku_id=sku, mode=a.type)
            return self._say("box_unknown", product=self._name(sku))
        if a.unit == "dozen" and quantity:
            self._say("dozen_note", n=quantity, qty=quantity * 12)
            quantity *= 12
        if quantity is None and a.type == "order_item" and self.offered.get(sku):
            quantity = self.offered[sku]
        if quantity is None:
            self.pending = Pending("quantity", sku_id=sku, mode=a.type)
            last = self._last_qty(sku)
            return self._say("ask_quantity", product=self._name(sku),
                             last=say("last_qty", self.language, qty=last) if last else "")
        if a.type == "add_item":
            if quantity == 0:
                return self._say("anything_else")
            return self._after_edit(self.cart.add_quantity(sku, quantity), sku)
        if quantity == 0:
            return self._after_edit(self.cart.remove_line(sku), sku)
        self._after_edit(self.cart.set_quantity(sku, quantity), sku)

    def _target(self, a: ActionProposal) -> str | None:
        """Resolve the product an item action refers to, or ask and return None."""
        pending = self.pending
        if not a.sku_hint:
            if pending and pending.sku_id and pending.kind in ("quantity", "alternative", "cross_sell"):
                return pending.sku_id
            if pending and pending.kind == "choose_sku":
                self._ask_choice(pending)
                return None
            cart = self._cart()
            if cart and len(cart.lines) == 1:
                return cart.lines[0].sku_id
            if self.focus:
                return self.focus
            self.pending = Pending("quantity_needs_product", quantity=a.quantity, mode=a.type)
            self._say("ask_product")
            return None

        if pending and pending.kind == "choose_sku":
            combined = self.cart.resolve(f"{pending.phrase} {a.sku_hint}")
            if combined.status == ResolveStatus.RESOLVED and combined.sku_id in pending.candidates:
                return combined.sku_id
            alone = self.cart.resolve(a.sku_hint)
            if alone.status == ResolveStatus.RESOLVED and alone.sku_id in pending.candidates:
                return alone.sku_id
            self.pending = None

        res = self.cart.resolve(a.sku_hint)
        phrase = parse_phrase(a.sku_hint)
        if res.status == ResolveStatus.NOT_FOUND and phrase.pack and self.focus:
            # Pack only ("1 litre", "500 wala"): about the product we are discussing.
            res = self.cart.resolve(f"{self._catalogue.get(self.focus).product_name} {a.sku_hint}")
        if res.status == ResolveStatus.RESOLVED:
            return res.sku_id
        if res.status == ResolveStatus.NOT_FOUND:
            self._turn_failed = True
            self._say("not_found")
            return None
        if res.status == ResolveStatus.PACK_UNAVAILABLE:
            parsed = parse_phrase(a.sku_hint).pack
            if parsed and a.type == "order_item" and a.quantity is None:
                line = self._single_line(res.candidates)
                if line and self._offer_volume(line, parsed[0], parsed[1], res.requested_pack):
                    return None
            options = ", ".join(self._pack_label(s) for s in res.candidates[:4])
            self.pending = Pending("choose_sku", candidates=res.candidates,
                                   phrase=self._single_line(res.candidates) or a.sku_hint,
                                   quantity=a.quantity, mode=a.type, unit=a.unit)
            self._say("pack_unavailable", requested=res.requested_pack, options=options)
            return None
        # Ambiguous: narrow only with facts from this call (what we offered / what is in the cart).
        for pool in (set(self.offered), {l.sku_id for l in (self._cart() or Cart(
                draft_id=None, version=0, lines=[], total_paise=0)).lines}):
            hits = [s for s in res.candidates if s in pool]
            if len(hits) == 1:
                return hits[0]
        line = self._single_line(res.candidates)
        self.pending = Pending("choose_sku", candidates=res.candidates, phrase=line or a.sku_hint,
                               quantity=a.quantity, mode=a.type, unit=a.unit,
                               sku_id=res.suggested_sku_id)
        self._ask_choice(self.pending)
        return None

    def _ask_choice(self, pending: Pending) -> None:
        options = ", ".join(self._pack_label(s) for s in pending.candidates[:4])
        line = self._single_line(pending.candidates)
        if line:
            self._say("choose_pack", line=line, options=options)
        else:
            self._say("choose_variant", options=options)

    def _single_line(self, skus: list[str]) -> str | None:
        lines = {self._catalogue.get(s).product_name for s in skus}
        return lines.pop() if len(lines) == 1 else None

    def _pack_label(self, sku: str) -> str:
        p = self._catalogue.get(sku)
        (level,) = self.cart.stock([sku])
        label = f"{p.display_name} {money(p.billing_price_paise)}"
        if level.status == StockStatus.OUT_OF_STOCK:
            label += f" ({say('no_stock', self.language)})"
        return label

    def _volume_request(self, a: ActionProposal) -> None:
        factor = {"litre": (1000, "ml"), "ml": (1, "ml"), "kg": (1000, "g"), "g": (1, "g")}[a.unit]
        amount, unit = a.quantity * factor[0], factor[1]
        res = self.cart.resolve(a.sku_hint) if a.sku_hint else None
        skus = ([res.sku_id] if res and res.sku_id else res.candidates if res else []) or \
            ([self.focus] if self.focus else [])
        line = self._single_line(skus) if skus else None
        if not line or not self._offer_volume(line, amount, unit, describe_pack(amount, unit)):
            self._turn_failed = True
            self._say("not_found")

    def _offer_volume(self, line: str, amount: float, unit: str, requested: str) -> bool:
        options = volume_options(self.cart, line, amount, unit)
        feasible = [o for o in options if o.feasible]
        if not options:
            return False
        if not feasible:
            sku = options[0].lines[0][0]
            self._say("out_of_stock", product=self._name(sku))
            return True
        choice = feasible[0]
        packs = " + ".join(say("pack_count", self.language, n=n, product=self._name(s))
                           for s, n in choice.lines)
        self.pending = Pending("proposal", lines=list(choice.lines))
        self._say("volume_offer", requested=requested, packs=packs, total=money(choice.total_paise))
        return True

    def _after_edit(self, result: EditResult, sku: str) -> None:
        name = self._name(sku)
        if result.outcome == EditOutcome.APPLIED:
            self._edited = True
            self.focus = sku
            self._events.append(f"cart_v{result.cart.version}")
            line = next((l for l in result.cart.lines if l.sku_id == sku), None)
            if self.confirm_cycle:
                return self._say("summary_changed") if not any(
                    o == say("summary_changed", self.language) for o in self._out) else None
            if line is None:
                return self._say("removed", product=name)
            return self._say("added", product=name, qty=line.quantity, total=money(line.line_total_paise))
        if result.outcome == EditOutcome.NO_CHANGE:
            line = next((l for l in result.cart.lines if l.sku_id == sku), None)
            if line is None:
                return self._say("not_in_cart", product=name)
            return self._say("no_change", product=name, qty=line.quantity)
        quote = result.quote
        issues = set(quote.issues) if quote else set()
        if QuoteIssue.OUT_OF_STOCK in issues:
            return self._offer_alternative(sku)
        if QuoteIssue.EXCEEDS_STOCK in issues and quote.max_feasible_quantity > 0:
            self.pending = Pending("proposal", lines=[(sku, quote.max_feasible_quantity)])
            self._events.append(f"stock_capped:{sku}:{quote.available_units}")
            return self._say("exceeds_stock", product=name, available=quote.max_feasible_quantity)
        if QuoteIssue.BELOW_MOQ in issues:
            self._say("below_moq", product=name, moq=quote.moq_units)
        self.pending = Pending("quantity", sku_id=sku)
        self._say("ask_quantity", product=name, last="")

    def _offer_alternative(self, sku: str) -> None:
        product = self._catalogue.get(sku)
        self._events.append(f"out_of_stock:{sku}")
        stock = {s.sku_id: s.available_units for s in self.cart.stock()}
        products = [p for p in self._catalogue.all()
                    if p.sku_id != sku and stock.get(p.sku_id, 0) >= p.moq_units]

        def distance(p) -> float:
            if p.pack_amount and product.pack_amount and p.pack_unit == product.pack_unit:
                return abs(math.log(p.pack_amount / product.pack_amount))
            return 99.0

        tiers = ([p for p in products if p.product_name == product.product_name],
                 [p for p in products if p.brand == product.brand and p.category == product.category],
                 [p for p in products if p.category == product.category])
        alt = next((min(t, key=lambda p: (distance(p), p.sku_id)) for t in tiers if t), None)
        text = say("out_of_stock", self.language, product=product.display_name)
        if alt is None:
            self._out.append(text + say("no_alternative", self.language))
            return
        self.pending = Pending("alternative", sku_id=alt.sku_id)
        self.offered = {alt.sku_id: None}
        self._out.append(text + say("offer_alternative", self.language, alt=alt.display_name,
                                    price=money(alt.billing_price_paise)))

    def _do_vague_quantity(self, a: ActionProposal) -> None:
        sku = self._target(a.model_copy(update={"type": "order_item"})) if a.sku_hint else \
            (self.pending.sku_id if self.pending and self.pending.sku_id else None) or self.focus
        if sku is None:
            cart = self._cart()
            sku = cart.lines[0].sku_id if cart and len(cart.lines) == 1 else None
        if sku is None:
            if not self._out:
                self.pending = Pending("quantity_needs_product")
                self._say("ask_product")
            return
        last = self._last_qty(sku)
        if a.relative == "same" and last:
            self.pending = Pending("proposal", lines=[(sku, last)])
            return self._say("same_as_last", product=self._name(sku), qty=last)
        self.pending = Pending("quantity", sku_id=sku)
        if last:
            return self._say("vague_quantity", product=self._name(sku), qty=last)
        self._say("vague_no_history", product=self._name(sku))

    # ------------------------------------------------------------------ queries

    def _price_line(self, sku: str) -> str:
        p = self._catalogue.get(sku)
        (level,) = self.cart.stock([sku])
        stock = {StockStatus.AVAILABLE: say("in_stock", self.language),
                 StockStatus.LOW: say("low_stock", self.language, n=level.available_units),
                 StockStatus.OUT_OF_STOCK: say("no_stock", self.language)}[level.status]
        return say("price", self.language, product=p.display_name,
                   price=money(p.billing_price_paise), stock=stock)

    def _do_ask_price(self, a: ActionProposal) -> None:
        if not a.sku_hint:
            if self.focus:
                return self._out.append(self._price_line(self.focus))
            self._say("ask_product")
            return
        res = self.cart.resolve(a.sku_hint)
        if res.status == ResolveStatus.NOT_FOUND:
            self._turn_failed = True
            return self._say("not_found")
        skus = [res.sku_id] if res.sku_id else res.candidates[:4]
        self._out.append(" ".join(self._price_line(s) for s in skus))

    _do_ask_stock = _do_ask_price

    # ================================================================== pending answers

    def _pending_affirm(self) -> None:
        p, self.pending = self.pending, None
        if p.kind in ("proposal", "pitch"):
            for sku, qty in p.lines:
                result = self.cart.set_quantity(sku, qty) if qty else self.cart.remove_line(sku)
                if p.kind == "pitch" and result.outcome == EditOutcome.APPLIED:
                    self.recs.record_feedback(sku, "accepted")
                self._after_edit(result, sku)
            return
        if p.kind in ("alternative", "cross_sell"):
            if p.kind == "cross_sell":
                self.recs.record_feedback(p.sku_id, "accepted")
            self.pending = Pending("quantity", sku_id=p.sku_id)
            return self._say("ask_quantity", product=self._name(p.sku_id), last="")
        if p.kind == "callback_choice":
            if len(p.options) == 1:
                return self._record_callback(p.options[0])
            self.pending = p
            return self._ask_callback(p.options)
        if p.kind == "discount_review":
            ticket = self.outcomes.record_escalation("discount_request",
                                                     "retailer asked for an additional discount")
            self._events.append(f"escalation:{ticket.ticket_id}")
            return self._say("discount_logged", ticket=ticket.ticket_id)
        if p.kind == "choose_sku" and p.sku_id:
            # "yes" to a pack question only confirms our suggested pack if we named it alone.
            self.pending = p
            return self._ask_choice(p)
        self.pending = p  # quantity / callback_when: "yes" is not an answer; ask again
        self._repeat_pending(p)

    def _pending_deny(self) -> None:
        p, self.pending = self.pending, None
        if p.kind == "cross_sell":
            self.recs.record_feedback(p.sku_id, "rejected")
            self._events.append(f"cross_sell_rejected:{p.sku_id}")
            self._say("cross_sell_declined")
            self._want_summary = True
            return
        if p.kind == "pitch":
            return None if self._has_edit else self._say("what_needed")
        if p.kind in ("callback_choice", "callback_when"):
            self._say("busy_close")
            return self._close("no_order")
        if p.kind == "discount_review":
            return None
        self._say("not_added")

    def _repeat_pending(self, p: Pending) -> None:
        if p.kind == "quantity" and p.sku_id:
            return self._say("ask_quantity", product=self._name(p.sku_id), last="")
        if p.kind == "callback_when":
            return self._say("ask_callback_time")
        if p.kind == "choose_sku":
            return self._ask_choice(p)
        self._say("ask_product")

    # ================================================================== confirmation

    def _summarize(self) -> None:
        result = self.cart.prepare_summary()
        if result.status == SummaryStatus.EMPTY_CART:
            return self._say("what_needed")
        if result.status == SummaryStatus.INFEASIBLE:
            quote = result.problems[0]
            if quote.max_feasible_quantity > 0:
                self.pending = Pending("proposal", lines=[(quote.sku_id, quote.max_feasible_quantity)])
                return self._say("exceeds_stock", product=quote.display_name,
                                 available=quote.max_feasible_quantity)
            self.pending = Pending("proposal", lines=[(quote.sku_id, 0)])
            self._say("out_of_stock", product=quote.display_name)
            return self._say("what_to_change")
        lines = ", ".join(say("summary_line", self.language, product=l.display_name, qty=l.quantity,
                              total=money(l.line_total_paise)) for l in result.lines)
        self._say("summary", lines=lines, total=money(result.total_paise))
        self.summary = SummaryToken(utterance_id=result.utterance_id, generation=result.generation,
                                    cart_version=result.cart_version)
        self._emit_summary = self.summary
        self.confirm_cycle = True
        self.interrupted = False
        self._set_state(ConvState.SUMMARY_PLAYING)
        self._events.append(f"summary:g{result.generation}:v{result.cart_version}")

    def _confirm(self) -> None:
        token = self.summary
        result = self.cart.confirm(token.utterance_id, self._text)
        if result.outcome in (ConfirmOutcome.COMMITTED, ConfirmOutcome.ALREADY_COMMITTED):
            order = result.order
            self._events.append(f"order_captured:{order.order_id}")
            self._say("order_captured", total=money(order.total_paise), ref=order.order_id[:6].upper())
            return self._close("order_captured")
        self._events.append(f"confirm_rejected:{result.outcome.value}")
        self.summary = None
        self._set_state(ConvState.DISCOVERY)
        if result.outcome == ConfirmOutcome.STOCK_CHANGED:
            self._say("stock_changed")
        elif result.outcome == ConfirmOutcome.PRICE_CHANGED:
            self._say("price_changed")
        self._want_summary = True

    # ================================================================== outcomes

    def _do_callback(self, a: ActionProposal) -> None:
        p = self.pending
        if p and p.kind == "callback_choice" and a.in_minutes is None \
                and (a.day or a.hour is not None):
            # The retailer named one of the offered slots ("aaj", "6 baje", "kal 5 baje").
            now = self._clock.now()
            picks = [o for o in p.options
                     if (a.day is None or (o.date() - now.date()).days == (a.day == "tomorrow"))
                     and (a.hour is None or (o.hour == a.hour and a.minute in (None, o.minute)))]
            if len(picks) == 1:
                self.pending = None
                return self._record_callback(picks[0])
        request = CallbackRequest(day=a.day, hour=a.hour, minute=a.minute, qualifier=a.qualifier,
                                  in_minutes=a.in_minutes)
        options = propose_callback_times(self._clock, request)
        if self.state in (ConvState.GREETING, ConvState.PERMISSION):
            self._set_state(ConvState.DISCOVERY)
        if not options:
            self.pending = Pending("callback_when")
            return self._say("ask_callback_time")
        self.pending = Pending("callback_choice", options=options)
        self._ask_callback(options)

    def _ask_callback(self, options: list[datetime]) -> None:
        now = self._clock.now()
        if len(options) == 1:
            return self._say("callback_one", when=when(options[0], now, self.language))
        self._say("callback_two", a=when(options[0], now, self.language),
                  b=when(options[1], now, self.language))

    def _record_callback(self, at: datetime) -> None:
        try:
            record = self.outcomes.record_callback(at, note="agreed on call")
        except InvalidOutcome:
            self.pending = Pending("callback_when")
            return self._say("callback_failed")
        self._events.append(f"callback:{record.callback_id}")
        self._say("callback_done", when=when(record.scheduled_at, self._clock.now(), self.language))
        self._close("callback_scheduled")

    def _do_busy(self, a: ActionProposal) -> None:
        if self.state in (ConvState.GREETING, ConvState.PERMISSION):
            self._set_state(ConvState.DISCOVERY)
        self.pending = Pending("callback_when")
        self._say("ask_callback_time")

    def _do_decline(self, a: ActionProposal) -> None:
        if self.pending and self.pending.kind == "cross_sell":
            return self._pending_deny()
        self.pending = None
        self._say("decline_close")
        self._close("refused" if self.mode == "outbound_sales" else "completed")

    def _do_no_need(self, a: ActionProposal) -> None:
        self.pending = None
        self._say("no_need_close")
        self._close("no_order")

    def _do_complaint(self, a: ActionProposal) -> None:
        ticket = self.outcomes.record_complaint(a.category or "other", a.text or self._text)
        self.complaint_in_call = True
        self._events.append(f"complaint:{ticket.ticket_id}")
        if self.state in (ConvState.GREETING, ConvState.PERMISSION):
            self._set_state(ConvState.DISCOVERY)
        text = say("complaint", self.language, ticket=ticket.ticket_id)
        cart = self._cart()
        if not self._has_edit and not (cart and cart.lines) and self.mode == "outbound_sales":
            text += say("after_complaint", self.language)
        self._out.append(text)

    def _do_human_request(self, a: ActionProposal) -> None:
        ticket = self.outcomes.record_escalation("human_request", a.text or self._text)
        self._events.append(f"escalation:{ticket.ticket_id}")
        self._say("human", ticket=ticket.ticket_id)
        self._close("escalated")

    def _do_discount_request(self, a: ActionProposal) -> None:
        price = ""
        if self.focus:
            p = self._catalogue.get(self.focus)
            price = f" ({p.display_name} {money(p.billing_price_paise)})"
        self.pending = Pending("discount_review")
        self._events.append("discount_requested")
        self._say("discount", price=price)

    def _do_market_insight(self, a: ActionProposal) -> None:
        insight_id = self.outcomes.record_insight(a.insight_kind or "other", a.text or self._text)
        self._events.append(f"insight:{insight_id}")
        self._say("insight")


def _other_shop_names(conn: sqlite3.Connection, own_retailer_id: str | None) -> tuple[str, ...]:
    """Lower-cased names of every other shop (full name, and its first two words when the
    name has three or more), for the privacy guard. Backend only: never sent anywhere."""
    if own_retailer_id is None:
        return ()
    own = (conn.execute("SELECT name FROM retailers WHERE retailer_id = ?",
                        (own_retailer_id,)).fetchone() or [""])[0].lower()
    names: set[str] = set()
    for (name,) in conn.execute("SELECT name FROM retailers WHERE retailer_id != ?",
                                (own_retailer_id,)):
        words = name.lower().split()
        for key in (" ".join(words), " ".join(words[:2]) if len(words) >= 3 else ""):
            if key and key not in own:
                names.add(key)
    return tuple(sorted(names))
