"""Outbound call eligibility and prioritisation (plan V5 §8.1, §8.10 'Retailer call urgency').

Eligibility precedes ranking. Order of rules:
  1. do-not-call                      -> blocked (nothing overrides it)
  2. preferred language not AI-ready  -> human queue (not silently dropped)
  3. open complaint/escalation        -> human queue (complaint first, no sales call)
  4. due agreed callback              -> eligible; overrides window, cooldown, attempt limits
  5. calling window, refusal cooldown, attempt limits, recent-order quiet period
Ranking among eligible: due callbacks (earliest first), then retailer-level urgency
(days since most recent order of any SKU / retailer cadence), then elapsed days, then ID.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from enum import Enum

from pydantic import BaseModel, ConfigDict

from app.business.errors import CallNotPermitted
from app.business.sessions import SessionManager, audit
from app.clock import SimClock
from app.domain.models import SessionContext
from app.scheduling.policy import DEFAULT_POLICY, ContactPolicy, urgency_ratio


class Route(str, Enum):
    AI_OUTBOUND = "ai_outbound"
    HUMAN_QUEUE = "human_queue"
    WAIT = "wait"          # not now (window, cooldown, limits); try later
    BLOCKED = "blocked"    # do-not-call


class Reason(str, Enum):
    DO_NOT_CALL = "do_not_call"
    LANGUAGE_NOT_SUPPORTED = "language_not_supported"
    OPEN_COMPLAINT = "open_complaint"
    CALLBACK_DUE = "callback_due"
    CALLBACK_OVERDUE = "callback_overdue"
    CALLBACK_PENDING = "callback_pending"
    OUTSIDE_WINDOW = "outside_window"
    REFUSAL_COOLDOWN = "refusal_cooldown"
    DAILY_ATTEMPT_LIMIT = "daily_attempt_limit"
    WEEKLY_ATTEMPT_LIMIT = "weekly_attempt_limit"
    RECENT_ORDER = "recent_order"
    REPLENISHMENT_DUE = "replenishment_due"
    NOT_YET_DUE = "not_yet_due"


class Eligibility(BaseModel):
    model_config = ConfigDict(frozen=True)

    retailer_id: str
    retailer_name: str
    language: str
    route: Route
    reasons: list[Reason]
    callback_id: str | None = None
    callback_at: str | None = None
    days_since_order: int
    cadence_days: int
    urgency: float
    explanation: str

    @property
    def eligible(self) -> bool:
        return self.route == Route.AI_OUTBOUND


class CallPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    as_of: str
    queue: list[Eligibility]        # ranked AI outbound calls
    human_queue: list[Eligibility]
    waiting: list[Eligibility]
    blocked: list[Eligibility]


def _fmt_ratio(value: float) -> str:
    return f"{value:.2f}"


class Scheduler:
    def __init__(self, conn: sqlite3.Connection, clock: SimClock,
                 policy: ContactPolicy = DEFAULT_POLICY):
        self._conn = conn
        self._clock = clock
        self._policy = policy

    # ------------------------------------------------------------------ facts

    def _last_order_date(self, retailer_id: str) -> date:
        hist = self._conn.execute("SELECT MAX(order_date) FROM purchase_history WHERE retailer_id = ?",
                                  (retailer_id,)).fetchone()[0]
        captured = self._conn.execute("SELECT MAX(confirmed_at) FROM orders WHERE retailer_id = ?",
                                      (retailer_id,)).fetchone()[0]
        dates = [date.fromisoformat(hist)] if hist else []
        if captured:
            dates.append(datetime.fromisoformat(captured).date())
        return max(dates) if dates else date.min

    def _attempts_since(self, retailer_id: str, since: datetime) -> int:
        """Unrequested outbound attempts (agreed callbacks do not count)."""
        return self._conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE retailer_id = ? AND mode = 'outbound_sales' "
            "AND callback_id IS NULL AND created_at > ?",
            (retailer_id, since.isoformat(timespec="seconds"))).fetchone()[0]

    def _last_refusal(self, retailer_id: str) -> datetime | None:
        value = self._conn.execute(
            "SELECT MAX(closed_at) FROM sessions WHERE retailer_id = ? AND outcome = 'refused'",
            (retailer_id,)).fetchone()[0]
        return datetime.fromisoformat(value) if value else None

    def _recent_order(self, retailer_id: str, since: datetime) -> bool:
        return self._conn.execute(
            "SELECT 1 FROM orders WHERE retailer_id = ? AND confirmed_at > ?",
            (retailer_id, since.isoformat(timespec="seconds"))).fetchone() is not None

    def _open_human_issue(self, retailer_id: str) -> bool:
        return self._conn.execute(
            "SELECT 1 FROM complaints WHERE retailer_id = ? AND status = 'open' "
            "UNION SELECT 1 FROM escalations WHERE retailer_id = ? AND status = 'open'",
            (retailer_id, retailer_id)).fetchone() is not None

    # ------------------------------------------------------------------ evaluation

    def evaluate(self, retailer_id: str) -> Eligibility:
        r = self._conn.execute(
            "SELECT r.retailer_id, r.name, r.preferred_language, p.* FROM retailers r "
            "JOIN retailer_preferences p USING (retailer_id) WHERE r.retailer_id = ?",
            (retailer_id,)).fetchone()
        if r is None:
            raise CallNotPermitted(f"unknown retailer {retailer_id}")
        now = self._clock.now()
        days = (now.date() - self._last_order_date(retailer_id)).days
        cadence = r["purchase_frequency_days"]
        ratio = urgency_ratio(days, cadence)
        base = dict(retailer_id=retailer_id, retailer_name=r["name"], language=r["preferred_language"],
                    days_since_order=days, cadence_days=cadence, urgency=round(ratio, 4))

        def result(route: Route, reasons: list[Reason], explanation: str, **extra) -> Eligibility:
            return Eligibility(route=route, reasons=reasons, explanation=explanation, **base, **extra)

        if r["do_not_call"]:
            return result(Route.BLOCKED, [Reason.DO_NOT_CALL], "Retailer asked not to be called.")
        if r["preferred_language"] not in self._policy.ai_languages:
            return result(Route.HUMAN_QUEUE, [Reason.LANGUAGE_NOT_SUPPORTED],
                          f"{r['preferred_language']} voice not verified for the AI agent; "
                          "route to a human caller.")
        if self._open_human_issue(retailer_id):
            return result(Route.HUMAN_QUEUE, [Reason.OPEN_COMPLAINT],
                          "Open complaint or escalation: human follow-up before any sales call.")

        cb = self._conn.execute(
            "SELECT callback_id, scheduled_at FROM callbacks WHERE retailer_id = ? AND status = 'pending'",
            (retailer_id,)).fetchone()
        if cb is not None:
            at = datetime.fromisoformat(cb["scheduled_at"])
            if at <= now:
                reasons = [Reason.CALLBACK_DUE]
                if now - at > self._policy.callback_overdue_after:
                    reasons.append(Reason.CALLBACK_OVERDUE)
                return result(Route.AI_OUTBOUND, reasons,
                              f"Agreed callback due at {at:%d %b %H:%M}.",
                              callback_id=cb["callback_id"], callback_at=cb["scheduled_at"])
            # A pending future callback means: do not call before the agreed time.
            return result(Route.WAIT, [Reason.CALLBACK_PENDING],
                          f"Callback agreed for {at:%d %b %H:%M}; wait until then.",
                          callback_id=cb["callback_id"], callback_at=cb["scheduled_at"])

        waits: list[Reason] = []
        minute = self._clock.minutes_since_midnight()
        if not (r["window_start_min"] <= minute < r["window_end_min"]):
            waits.append(Reason.OUTSIDE_WINDOW)
        refused = self._last_refusal(retailer_id)
        if refused is not None and now - refused < self._policy.refusal_cooldown:
            waits.append(Reason.REFUSAL_COOLDOWN)
        if self._attempts_since(retailer_id, now - timedelta(hours=24)) >= self._policy.max_attempts_24h:
            waits.append(Reason.DAILY_ATTEMPT_LIMIT)
        if self._attempts_since(retailer_id, now - timedelta(days=7)) >= self._policy.max_attempts_7d:
            waits.append(Reason.WEEKLY_ATTEMPT_LIMIT)
        if self._recent_order(retailer_id, now - self._policy.recent_order_quiet):
            waits.append(Reason.RECENT_ORDER)
        if waits:
            return result(Route.WAIT, waits, "Not now: " + ", ".join(w.value for w in waits) + ".")

        due = Reason.REPLENISHMENT_DUE if ratio >= 1 else Reason.NOT_YET_DUE
        return result(Route.AI_OUTBOUND, [due],
                      f"Last order {days} days ago against a usual {cadence}-day cycle "
                      f"(ratio {_fmt_ratio(ratio)}).")

    def plan(self) -> CallPlan:
        ids = [row[0] for row in self._conn.execute("SELECT retailer_id FROM retailers ORDER BY retailer_id")]
        evaluated = [self.evaluate(rid) for rid in ids]
        queue = sorted((e for e in evaluated if e.route == Route.AI_OUTBOUND), key=self._rank_key)
        return CallPlan(
            as_of=self._clock.iso(),
            queue=queue,
            human_queue=[e for e in evaluated if e.route == Route.HUMAN_QUEUE],
            waiting=[e for e in evaluated if e.route == Route.WAIT],
            blocked=[e for e in evaluated if e.route == Route.BLOCKED],
        )

    @staticmethod
    def _rank_key(e: Eligibility):
        has_callback = e.callback_id is not None
        return (not has_callback, e.callback_at or "", -e.urgency, -e.days_since_order, e.retailer_id)

    # ------------------------------------------------------------------ entry point

    def start_call(self, retailer_id: str, sessions: SessionManager) -> SessionContext:
        """The only application entry point for outbound calls: re-evaluates eligibility now."""
        decision = self.evaluate(retailer_id)
        if not decision.eligible:
            audit(self._conn, self._clock, None, "call_blocked", "start_call",
                  f"retailer={retailer_id} route={decision.route.value} "
                  f"reasons={','.join(r.value for r in decision.reasons)}")
            raise CallNotPermitted(decision.explanation)
        contact = self._conn.execute("SELECT contact_id FROM retailers WHERE retailer_id = ?",
                                     (retailer_id,)).fetchone()[0]
        return sessions.start_outbound(contact, callback_id=decision.callback_id)
