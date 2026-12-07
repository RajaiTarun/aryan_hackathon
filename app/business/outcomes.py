"""Non-order call outcomes as typed, scoped records (plan V5 §8.5).

record_callback (CS02), update_do_not_call (CS16), record_complaint (CS06),
record_escalation (CS08/CS10), record_insight (CS19). Free text is bounded and stored as
data; it is never fed back to the model as instructions.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict

from app.business.errors import BusinessError, NotFound
from app.business.scope import RetailerScope
from app.business.sessions import audit
from app.clock import IST
from app.storage.db import transaction

MAX_TEXT = 500
MAX_CALLBACK_AHEAD = timedelta(days=30)

COMPLAINT_CATEGORIES = frozenset({"wrong_quantity", "wrong_product", "damaged", "delivery",
                                  "quality", "billing", "other"})
ESCALATION_REASONS = frozenset({"human_request", "complaint", "discount_request", "delivery_request",
                                "unsupported_language", "clarification_failed", "other"})
INSIGHT_KINDS = frozenset({"competitor_promotion", "demand_signal", "stock_position",
                           "local_event", "other"})


class InvalidOutcome(BusinessError):
    pass


class CallbackRecord(BaseModel):
    model_config = ConfigDict(frozen=True)
    callback_id: str
    scheduled_at: datetime
    note: str
    superseded: list[str]


class Ticket(BaseModel):
    model_config = ConfigDict(frozen=True)
    ticket_id: str
    kind: str


def clean_text(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    if not cleaned:
        raise InvalidOutcome("text must not be empty")
    return cleaned[:MAX_TEXT]


class OutcomeService(RetailerScope):
    """Outcome records for the session's own retailer. No identity arguments."""

    def record_callback(self, scheduled_at: datetime, note: str = "") -> CallbackRecord:
        """Store an agreed callback at an absolute future IST time. Replaces any pending one."""
        row = self._row("record_callback")
        if scheduled_at.tzinfo is None:
            raise InvalidOutcome("callback time must be timezone-aware")
        when = scheduled_at.astimezone(IST)
        now = self._clock.now()
        if when <= now:
            raise InvalidOutcome("callback time must be in the future")
        if when - now > MAX_CALLBACK_AHEAD:
            raise InvalidOutcome("callback time is too far ahead")
        if self._dnc(row["retailer_id"]):
            raise InvalidOutcome("retailer is on do-not-call; no callback can be scheduled")
        note_text = re.sub(r"\s+", " ", note or "").strip()[:MAX_TEXT]
        callback_id = f"CB-{self.session_id[:8]}-{self._count('callbacks') + 1:04d}"
        with transaction(self._conn):
            superseded = [r[0] for r in self._conn.execute(
                "SELECT callback_id FROM callbacks WHERE retailer_id = ? AND status = 'pending'",
                (row["retailer_id"],))]
            self._conn.execute("UPDATE callbacks SET status = 'superseded' "
                               "WHERE retailer_id = ? AND status = 'pending'", (row["retailer_id"],))
            self._conn.execute(
                "INSERT INTO callbacks (callback_id, retailer_id, source_session_id, scheduled_at, "
                "note, status, created_at) VALUES (?,?,?,?,?,'pending',?)",
                (callback_id, row["retailer_id"], self.session_id, when.isoformat(timespec="seconds"),
                 note_text, self._clock.iso()))
        audit(self._conn, self._clock, self.session_id, "callback_recorded", callback_id,
              when.isoformat(timespec="seconds"))
        return CallbackRecord(callback_id=callback_id, scheduled_at=when, note=note_text,
                              superseded=superseded)

    def update_do_not_call(self) -> None:
        """CS16: stop all outbound contact immediately and cancel pending callbacks.

        Allowed before identity verification: honouring 'do not call this number' is a safety
        action that discloses nothing.
        """
        row = self._row("update_do_not_call", require_verified=False)
        with transaction(self._conn):
            self._conn.execute("UPDATE retailer_preferences SET do_not_call = 1 WHERE retailer_id = ?",
                               (row["retailer_id"],))
            self._conn.execute("UPDATE callbacks SET status = 'cancelled' "
                               "WHERE retailer_id = ? AND status = 'pending'", (row["retailer_id"],))
        audit(self._conn, self._clock, self.session_id, "do_not_call_set", "update_do_not_call",
              "verified" if row["identity_verified"] else "unverified requester")

    def record_complaint(self, category: str, description: str,
                         related_order_id: str | None = None) -> Ticket:
        row = self._row("record_complaint")
        if category not in COMPLAINT_CATEGORIES:
            raise InvalidOutcome(f"unknown complaint category {category!r}")
        text = clean_text(description)
        if related_order_id is not None and self._conn.execute(
                "SELECT 1 FROM orders WHERE order_id = ? AND retailer_id = ?",
                (related_order_id, row["retailer_id"])).fetchone() is None:
            raise NotFound("related order not found for this retailer")
        with transaction(self._conn):
            ticket = f"CMP-{self._count('complaints') + 1:04d}"
            self._conn.execute(
                "INSERT INTO complaints VALUES (?,?,?,?,?,?, 'open', ?)",
                (ticket, row["retailer_id"], self.session_id, category, text, related_order_id,
                 self._clock.iso()))
        audit(self._conn, self._clock, self.session_id, "complaint_recorded", ticket, category)
        return Ticket(ticket_id=ticket, kind="complaint")

    def record_escalation(self, reason: str, summary: str) -> Ticket:
        """Simulated human hand-over ticket; does not claim a real human has been reached."""
        row = self._row("record_escalation")
        if reason not in ESCALATION_REASONS:
            raise InvalidOutcome(f"unknown escalation reason {reason!r}")
        text = clean_text(summary)
        with transaction(self._conn):
            ticket = f"ESC-{self._count('escalations') + 1:04d}"
            self._conn.execute("INSERT INTO escalations VALUES (?,?,?,?,?, 'open', ?)",
                               (ticket, row["retailer_id"], self.session_id, reason, text,
                                self._clock.iso()))
        audit(self._conn, self._clock, self.session_id, "escalation_recorded", ticket, reason)
        return Ticket(ticket_id=ticket, kind="escalation")

    def record_insight(self, kind: str, text: str, sku_id: str | None = None) -> int:
        row = self._row("record_insight")
        if kind not in INSIGHT_KINDS:
            raise InvalidOutcome(f"unknown insight kind {kind!r}")
        if sku_id is not None:
            self._catalogue.get(sku_id)
        cur = self._conn.execute(
            "INSERT INTO insights (retailer_id, session_id, kind, sku_id, text, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (row["retailer_id"], self.session_id, kind, sku_id, clean_text(text), self._clock.iso()))
        return int(cur.lastrowid)

    # ------------------------------------------------------------------ helpers

    def _dnc(self, retailer_id: str) -> bool:
        return bool(self._conn.execute(
            "SELECT do_not_call FROM retailer_preferences WHERE retailer_id = ?",
            (retailer_id,)).fetchone()[0])

    def _count(self, table: str) -> int:
        assert table in {"callbacks", "complaints", "escalations"}
        return self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
