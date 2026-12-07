"""Server-side session creation and identity binding.

The retailer bound to a session comes only from a server-issued contact token (outbound:
the scheduler's chosen synthetic contact; inbound: the simulated account login). Nothing
the caller says, and nothing the model proposes, can change it.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Callable

from app.business.errors import CallNotPermitted, NotFound, SessionClosed, UnknownSession
from app.clock import SimClock
from app.domain.models import Mode, SessionContext

OUTBOUND_START_STATE = "greeting"
INBOUND_START_STATE = "ask_intent"

# Non-order outcomes are first-class results (plan V5 §1).
SESSION_OUTCOMES = frozenset({
    "order_captured", "callback_scheduled", "refused", "no_order", "complaint_recorded",
    "escalated", "do_not_call", "wrong_party", "no_answer", "failed", "completed",
})


def audit(conn: sqlite3.Connection, clock: SimClock, session_id: str | None, kind: str,
          action: str, detail: str = "") -> None:
    conn.execute("INSERT INTO audit_events (session_id, at, kind, action, detail) VALUES (?,?,?,?,?)",
                 (session_id, clock.iso(), kind, action, detail))


class SessionManager:
    def __init__(self, conn: sqlite3.Connection, clock: SimClock,
                 id_factory: Callable[[], str] = lambda: uuid.uuid4().hex):
        self._conn = conn
        self._clock = clock
        self._new_id = id_factory

    # ------------------------------------------------------------------ creation

    def _retailer_by_contact(self, contact_id: str) -> sqlite3.Row:
        row = self._conn.execute(
            "SELECT r.retailer_id, r.distributor_id, r.preferred_language, p.do_not_call "
            "FROM retailers r JOIN retailer_preferences p USING (retailer_id) "
            "WHERE r.contact_id = ?", (contact_id,)).fetchone()
        if row is None:
            raise NotFound("unknown contact token")
        return row

    def _insert(self, *, mode: Mode, role: str, retailer_id: str | None, distributor_id: str | None,
                language: str, verified: bool, state: str,
                callback_id: str | None = None) -> SessionContext:
        session_id = self._new_id()
        self._conn.execute(
            "INSERT INTO sessions (session_id, mode, role, retailer_id, distributor_id, language, "
            "identity_verified, state, callback_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (session_id, mode, role, retailer_id, distributor_id, language, int(verified), state,
             callback_id, self._clock.iso()))
        audit(self._conn, self._clock, session_id, "session_started", mode,
              f"role={role}" + (f" callback={callback_id}" if callback_id else ""))
        return self.get(session_id)

    def start_outbound(self, contact_id: str, *, callback_id: str | None = None) -> SessionContext:
        """Begin a simulated outbound call. Identity is unverified until name confirmation.

        Low-level: enforces only the hard do-not-call rule. Application code must start
        outbound calls through ``Scheduler.start_call`` so eligibility is always checked.
        """
        row = self._retailer_by_contact(contact_id)
        if row["do_not_call"]:
            audit(self._conn, self._clock, None, "call_blocked", "start_outbound",
                  f"do_not_call retailer={row['retailer_id']}")
            raise CallNotPermitted("retailer has asked not to be called")
        if callback_id is not None:
            pending = self._conn.execute(
                "SELECT 1 FROM callbacks WHERE callback_id = ? AND retailer_id = ? AND status = 'pending'",
                (callback_id, row["retailer_id"])).fetchone()
            if pending is None:
                raise CallNotPermitted("no pending callback with that id for this retailer")
        ctx = self._insert(mode="outbound_sales", role="retailer", retailer_id=row["retailer_id"],
                           distributor_id=row["distributor_id"],
                           language=row["preferred_language"], verified=False,
                           state=OUTBOUND_START_STATE, callback_id=callback_id)
        if callback_id is not None:
            self._conn.execute(
                "UPDATE callbacks SET status = 'completed', fulfilled_session_id = ? WHERE callback_id = ?",
                (ctx.session_id, callback_id))
        return ctx

    def start_inbound(self, account_token: str) -> SessionContext:
        """Retailer-initiated call via simulated authenticated account (not production auth).

        Do-not-call restricts outbound contact only; a voluntary inbound query is allowed.
        """
        row = self._retailer_by_contact(account_token)
        return self._insert(mode="inbound_assistance", role="retailer",
                            retailer_id=row["retailer_id"], distributor_id=row["distributor_id"],
                            language=row["preferred_language"], verified=True,
                            state=INBOUND_START_STATE)

    def start_distributor(self, distributor_id: str) -> SessionContext:
        if self._conn.execute("SELECT 1 FROM distributors WHERE distributor_id = ?",
                              (distributor_id,)).fetchone() is None:
            raise NotFound("unknown distributor")
        return self._insert(mode="inbound_assistance", role="distributor", retailer_id=None,
                            distributor_id=distributor_id, language="English", verified=True,
                            state="operator")

    # ------------------------------------------------------------------ lifecycle

    def get(self, session_id: str) -> SessionContext:
        row = self._conn.execute("SELECT * FROM sessions WHERE session_id = ?",
                                 (session_id,)).fetchone()
        if row is None:
            raise UnknownSession(session_id)
        return SessionContext(
            session_id=row["session_id"], mode=row["mode"], role=row["role"],
            retailer_id=row["retailer_id"], distributor_id=row["distributor_id"],
            language=row["language"], identity_verified=bool(row["identity_verified"]),
            state=row["state"])

    def is_closed(self, session_id: str) -> bool:
        row = self._conn.execute("SELECT closed_at FROM sessions WHERE session_id = ?",
                                 (session_id,)).fetchone()
        if row is None:
            raise UnknownSession(session_id)
        return row["closed_at"] is not None

    def confirm_identity(self, session_id: str) -> SessionContext:
        """Record that the person confirmed they are the named retailer (outbound)."""
        self._require_open(session_id)
        self._conn.execute("UPDATE sessions SET identity_verified = 1 WHERE session_id = ?",
                           (session_id,))
        audit(self._conn, self._clock, session_id, "identity_verified", "name_confirmation")
        return self.get(session_id)

    def set_state(self, session_id: str, state: str) -> None:
        self._require_open(session_id)
        self._conn.execute("UPDATE sessions SET state = ? WHERE session_id = ?", (state, session_id))

    def set_language(self, session_id: str, language: str) -> None:
        self._require_open(session_id)
        self._conn.execute("UPDATE sessions SET language = ? WHERE session_id = ?",
                           (language, session_id))

    def close(self, session_id: str, outcome: str) -> None:
        if outcome not in SESSION_OUTCOMES:
            raise ValueError(f"unknown session outcome {outcome!r}")
        self._require_open(session_id)
        self._conn.execute(
            "UPDATE sessions SET state = 'closed', outcome = ?, closed_at = ? WHERE session_id = ?",
            (outcome, self._clock.iso(), session_id))
        audit(self._conn, self._clock, session_id, "session_closed", outcome)

    def mark_wrong_party(self, session_id: str) -> None:
        """CS15: the person is not the named retailer. Close without disclosing anything."""
        self._require_open(session_id)
        self._conn.execute("UPDATE sessions SET identity_verified = 0 WHERE session_id = ?",
                           (session_id,))
        self.close(session_id, "wrong_party")

    def _require_open(self, session_id: str) -> None:
        if self.is_closed(session_id):
            raise SessionClosed(session_id)
