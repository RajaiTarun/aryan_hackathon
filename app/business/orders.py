"""Draft cart, versioned summary playback and confirmation-gated order commit (plan V5 §8.4).

Invariants enforced here, independent of the conversation controller or the LLM:
1. Only feasible lines enter the cart (stock, MOQ, positive integer quantity).
2. Every applied edit bumps the cart version and supersedes outstanding summaries.
3. A summary must finish playing (client event matching utterance_id + generation +
   cart version) before assent can commit it; early, stale or cancelled summaries cannot.
4. Commit rechecks price and stock inside one IMMEDIATE transaction and decrements
   available-to-promise conditionally, so inventory can never go negative.
5. Commit is idempotent per finished summary: retries return the existing order.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Callable

from app.business.errors import NotFound
from app.business.scope import RetailerScope
from app.business.sessions import audit
from app.domain.models import (
    Cart,
    CartLine,
    ConfirmOutcome,
    ConfirmResult,
    EditOutcome,
    EditResult,
    OrderLineRecord,
    OrderRecord,
    PlaybackOutcome,
    PlaybackResult,
    SummaryResult,
    SummaryStatus,
)
from app.domain.money import line_total_paise
from app.storage.db import transaction


class _Abort(Exception):
    def __init__(self, outcome: ConfirmOutcome, reason: str):
        super().__init__(reason)
        self.outcome = outcome
        self.reason = reason


class CartService(RetailerScope):
    """Cart and order operations for the session's own retailer. No identity arguments."""

    _new_id: Callable[[], str] = staticmethod(lambda: uuid.uuid4().hex)

    # ------------------------------------------------------------------ reads

    def _open_draft(self) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM drafts WHERE session_id = ? AND status = 'open'",
            (self.session_id,)).fetchone()

    def _lines(self, draft_id: str) -> list[CartLine]:
        lines = []
        for r in self._conn.execute(
                "SELECT sku_id, quantity FROM draft_lines WHERE draft_id = ? ORDER BY position",
                (draft_id,)):
            product = self._catalogue.get(r["sku_id"])
            lines.append(CartLine(
                sku_id=r["sku_id"], display_name=product.display_name, quantity=r["quantity"],
                unit_price_paise=product.billing_price_paise,
                line_total_paise=line_total_paise(product.billing_price_paise, r["quantity"])))
        return lines

    def _cart(self) -> Cart:
        draft = self._open_draft()
        if draft is None:
            return Cart(draft_id=None, version=0, lines=[], total_paise=0)
        lines = self._lines(draft["draft_id"])
        return Cart(draft_id=draft["draft_id"], version=draft["version"], lines=lines,
                    total_paise=sum(line.line_total_paise for line in lines))

    def cart(self) -> Cart:
        self._row("get_cart")
        return self._cart()

    # ------------------------------------------------------------------ edits

    def set_quantity(self, sku_id: str, quantity: int) -> EditResult:
        """Replace the line's quantity (CS04: 'make it 15', not 'add 15')."""
        self._row("edit_draft")
        return self._apply(sku_id, lambda current: quantity)

    def add_quantity(self, sku_id: str, delta: int) -> EditResult:
        """Add to the existing quantity ('5 more')."""
        self._row("edit_draft")
        if not isinstance(delta, int) or isinstance(delta, bool) or delta < 1:
            return EditResult(outcome=EditOutcome.REJECTED, cart=self._cart(),
                              reason="added quantity must be a positive whole number")
        return self._apply(sku_id, lambda current: current + delta)

    def remove_line(self, sku_id: str) -> EditResult:
        self._row("edit_draft")
        self._catalogue.get(sku_id)
        draft = self._open_draft()
        if draft is None or not self._conn.execute(
                "SELECT 1 FROM draft_lines WHERE draft_id = ? AND sku_id = ?",
                (draft["draft_id"], sku_id)).fetchone():
            return EditResult(outcome=EditOutcome.NO_CHANGE, cart=self._cart(),
                              reason="product not in cart")
        with transaction(self._conn):
            self._conn.execute("DELETE FROM draft_lines WHERE draft_id = ? AND sku_id = ?",
                               (draft["draft_id"], sku_id))
            self._bump(draft["draft_id"])
        return EditResult(outcome=EditOutcome.APPLIED, cart=self._cart())

    def clear(self) -> EditResult:
        self._row("edit_draft")
        draft = self._open_draft()
        if draft is None or not self._lines(draft["draft_id"]):
            return EditResult(outcome=EditOutcome.NO_CHANGE, cart=self._cart())
        with transaction(self._conn):
            self._conn.execute("DELETE FROM draft_lines WHERE draft_id = ?", (draft["draft_id"],))
            self._bump(draft["draft_id"])
        return EditResult(outcome=EditOutcome.APPLIED, cart=self._cart())

    def _apply(self, sku_id: str, new_quantity: Callable[[int], int]) -> EditResult:
        self._catalogue.get(sku_id)
        draft = self._open_draft()
        current = 0
        if draft is not None:
            row = self._conn.execute(
                "SELECT quantity FROM draft_lines WHERE draft_id = ? AND sku_id = ?",
                (draft["draft_id"], sku_id)).fetchone()
            current = row["quantity"] if row else 0
        target = new_quantity(current)
        quote = self.quote(sku_id, target)
        if not quote.feasible:
            return EditResult(outcome=EditOutcome.REJECTED, cart=self._cart(), quote=quote,
                              reason=",".join(i.value for i in quote.issues))
        if target == current:
            return EditResult(outcome=EditOutcome.NO_CHANGE, cart=self._cart(), quote=quote)
        with transaction(self._conn):
            draft_id = draft["draft_id"] if draft is not None else self._create_draft()
            if current:
                self._conn.execute(
                    "UPDATE draft_lines SET quantity = ? WHERE draft_id = ? AND sku_id = ?",
                    (target, draft_id, sku_id))
            else:
                position = self._conn.execute(
                    "SELECT COALESCE(MAX(position), 0) + 1 FROM draft_lines WHERE draft_id = ?",
                    (draft_id,)).fetchone()[0]
                self._conn.execute("INSERT INTO draft_lines VALUES (?,?,?,?)",
                                   (draft_id, sku_id, target, position))
            self._bump(draft_id)
        return EditResult(outcome=EditOutcome.APPLIED, cart=self._cart(), quote=quote)

    def _create_draft(self) -> str:
        draft_id = self._new_id()
        self._conn.execute(
            "INSERT INTO drafts (draft_id, session_id, version, status, updated_at) "
            "VALUES (?,?,0,'open',?)", (draft_id, self.session_id, self._clock.iso()))
        return draft_id

    def _bump(self, draft_id: str) -> None:
        self._conn.execute("UPDATE drafts SET version = version + 1, updated_at = ? WHERE draft_id = ?",
                           (self._clock.iso(), draft_id))
        self._supersede_outstanding()

    def _supersede_outstanding(self) -> None:
        self._conn.execute(
            "UPDATE summaries SET status = 'superseded' "
            "WHERE session_id = ? AND status IN ('playing', 'finished')", (self.session_id,))

    # ------------------------------------------------------------------ summary + playback

    def prepare_summary(self) -> SummaryResult:
        """Create the authoritative read-back for the current cart version. It is now 'playing'."""
        self._row("prepare_summary")
        cart = self._cart()
        if not cart.lines:
            return SummaryResult(status=SummaryStatus.EMPTY_CART)
        problems = [q for q in (self.quote(line.sku_id, line.quantity) for line in cart.lines)
                    if not q.feasible]
        if problems:
            return SummaryResult(status=SummaryStatus.INFEASIBLE, cart_version=cart.version,
                                 lines=cart.lines, total_paise=cart.total_paise, problems=problems)
        utterance_id = self._new_id()
        with transaction(self._conn):
            self._supersede_outstanding()
            generation = self._conn.execute(
                "SELECT COALESCE(MAX(generation), 0) + 1 FROM summaries WHERE session_id = ?",
                (self.session_id,)).fetchone()[0]
            lines_json = json.dumps([line.model_dump() for line in cart.lines], sort_keys=True)
            self._conn.execute(
                "INSERT INTO summaries (utterance_id, session_id, draft_id, cart_version, generation, "
                "lines_json, total_paise, status, created_at) VALUES (?,?,?,?,?,?,?,'playing',?)",
                (utterance_id, self.session_id, cart.draft_id, cart.version, generation, lines_json,
                 cart.total_paise, self._clock.iso()))
        return SummaryResult(status=SummaryStatus.READY, utterance_id=utterance_id,
                             generation=generation, cart_version=cart.version, lines=cart.lines,
                             total_paise=cart.total_paise)

    def _summary(self, utterance_id: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM summaries WHERE utterance_id = ? AND session_id = ?",
            (utterance_id, self.session_id)).fetchone()

    def playback_finished(self, utterance_id: str, generation: int) -> PlaybackResult:
        """Client reports natural end of all summary audio segments."""
        self._row("playback_finished")
        summary = self._summary(utterance_id)
        reason = None
        if summary is None:
            reason = "unknown utterance"
        elif summary["generation"] != generation:
            reason = "stale generation"
        elif summary["status"] != "playing":
            reason = f"summary is {summary['status']}"
        else:
            draft = self._open_draft()
            if draft is None or draft["draft_id"] != summary["draft_id"] \
                    or draft["version"] != summary["cart_version"]:
                self._conn.execute("UPDATE summaries SET status = 'superseded' WHERE utterance_id = ?",
                                   (utterance_id,))
                reason = "cart changed during playback"
        if reason:
            audit(self._conn, self._clock, self.session_id, "playback_rejected", "finished", reason)
            return PlaybackResult(outcome=PlaybackOutcome.REJECTED, reason=reason)
        self._conn.execute(
            "UPDATE summaries SET status = 'finished', finished_at = ? "
            "WHERE utterance_id = ? AND status = 'playing'", (self._clock.iso(), utterance_id))
        return PlaybackResult(outcome=PlaybackOutcome.ACCEPTED)

    def playback_cancelled(self, utterance_id: str, generation: int) -> PlaybackResult:
        """Stop, interruption or disconnect: the summary can no longer be confirmed."""
        self._row("playback_cancelled")
        summary = self._summary(utterance_id)
        if summary is None or summary["generation"] != generation:
            return PlaybackResult(outcome=PlaybackOutcome.REJECTED, reason="unknown or stale summary")
        if summary["status"] in ("playing", "finished"):
            self._conn.execute("UPDATE summaries SET status = 'cancelled' WHERE utterance_id = ?",
                               (utterance_id,))
        return PlaybackResult(outcome=PlaybackOutcome.ACCEPTED)

    # ------------------------------------------------------------------ confirmation + commit

    def confirm(self, utterance_id: str, assent_text: str) -> ConfirmResult:
        """Commit the order read back in ``utterance_id`` after explicit assent.

        The controller calls this only after interpreting an explicit "yes" that arrived
        after playback finished. This method independently re-verifies every precondition.
        """
        row = self._row("confirm_order")
        if not assent_text or not assent_text.strip():
            return ConfirmResult(outcome=ConfirmOutcome.NO_SUMMARY, reason="explicit assent required")

        existing = self._conn.execute(
            "SELECT order_id FROM orders WHERE summary_utterance_id = ? AND session_id = ?",
            (utterance_id, self.session_id)).fetchone()
        if existing:
            return ConfirmResult(outcome=ConfirmOutcome.ALREADY_COMMITTED,
                                 order=self._record(existing["order_id"]))

        summary = self._summary(utterance_id)
        if summary is None:
            return ConfirmResult(outcome=ConfirmOutcome.NO_SUMMARY, reason="no such summary")
        if summary["status"] == "playing":
            return ConfirmResult(outcome=ConfirmOutcome.SUMMARY_NOT_FINISHED,
                                 reason="summary has not finished playing")
        if summary["status"] != "finished":
            return ConfirmResult(outcome=ConfirmOutcome.SUMMARY_INVALIDATED,
                                 reason=f"summary is {summary['status']}")
        draft = self._open_draft()
        if draft is None or draft["draft_id"] != summary["draft_id"] \
                or draft["version"] != summary["cart_version"]:
            self._conn.execute("UPDATE summaries SET status = 'superseded' WHERE utterance_id = ?",
                               (utterance_id,))
            return ConfirmResult(outcome=ConfirmOutcome.SUMMARY_INVALIDATED,
                                 reason="cart changed after summary")

        spoken = json.loads(summary["lines_json"])
        idempotency_key = f"{self.session_id}:{draft['draft_id']}:v{draft['version']}"
        order_id = self._new_id()
        try:
            with transaction(self._conn):
                current = {r["sku_id"]: r["quantity"] for r in self._conn.execute(
                    "SELECT sku_id, quantity FROM draft_lines WHERE draft_id = ?",
                    (draft["draft_id"],))}
                if current != {line["sku_id"]: line["quantity"] for line in spoken}:
                    raise _Abort(ConfirmOutcome.SUMMARY_INVALIDATED, "cart differs from summary")
                total = 0
                for line in spoken:
                    price = self._conn.execute(
                        "SELECT billing_price_paise FROM products WHERE sku_id = ?",
                        (line["sku_id"],)).fetchone()[0]
                    if price != line["unit_price_paise"]:
                        raise _Abort(ConfirmOutcome.PRICE_CHANGED, f"price changed for {line['sku_id']}")
                    cur = self._conn.execute(
                        "UPDATE distributor_inventory SET available_units = available_units - ? "
                        "WHERE distributor_id = ? AND sku_id = ? AND available_units >= ?",
                        (line["quantity"], row["distributor_id"], line["sku_id"], line["quantity"]))
                    if cur.rowcount != 1:
                        raise _Abort(ConfirmOutcome.STOCK_CHANGED,
                                     f"insufficient stock for {line['sku_id']}")
                    total += line_total_paise(price, line["quantity"])
                self._conn.execute(
                    "INSERT INTO orders (order_id, idempotency_key, session_id, retailer_id, "
                    "distributor_id, draft_id, cart_version, summary_utterance_id, total_paise, "
                    "status, assent_text, confirmed_at) VALUES (?,?,?,?,?,?,?,?,?,'captured',?,?)",
                    (order_id, idempotency_key, self.session_id, row["retailer_id"],
                     row["distributor_id"], draft["draft_id"], draft["version"], utterance_id,
                     total, assent_text.strip(), self._clock.iso()))
                self._conn.executemany(
                    "INSERT INTO order_lines VALUES (?,?,?,?,?)",
                    [(order_id, line["sku_id"], line["quantity"], line["unit_price_paise"],
                      line["line_total_paise"]) for line in spoken])
                self._conn.execute("UPDATE drafts SET status = 'committed', updated_at = ? "
                                   "WHERE draft_id = ?", (self._clock.iso(), draft["draft_id"]))
                record = self._record(order_id)
                self._conn.execute(
                    "INSERT INTO distributor_outbox (order_id, distributor_id, payload_json, created_at) "
                    "VALUES (?,?,?,?)", (order_id, row["distributor_id"], record.model_dump_json(),
                                         self._clock.iso()))
        except _Abort as abort:
            # Transaction rolled back; the summary can no longer be confirmed.
            self._conn.execute("UPDATE summaries SET status = 'superseded' WHERE utterance_id = ?",
                               (utterance_id,))
            audit(self._conn, self._clock, self.session_id, "confirm_rejected",
                  abort.outcome.value, abort.reason)
            return ConfirmResult(outcome=abort.outcome, reason=abort.reason)
        audit(self._conn, self._clock, self.session_id, "order_captured", order_id,
              f"total_paise={total}")
        return ConfirmResult(outcome=ConfirmOutcome.COMMITTED, order=record)

    # ------------------------------------------------------------------ records

    def _record(self, order_id: str) -> OrderRecord:
        o = self._conn.execute(
            "SELECT * FROM orders WHERE order_id = ? AND retailer_id = "
            "(SELECT retailer_id FROM sessions WHERE session_id = ?)",
            (order_id, self.session_id)).fetchone()
        if o is None:
            raise NotFound("order not found for this retailer")
        lines = [OrderLineRecord(sku_id=r["sku_id"],
                                 product=self._catalogue.get(r["sku_id"]).display_name,
                                 quantity=r["quantity"], unit_price_paise=r["unit_price_paise"],
                                 line_total_paise=r["line_total_paise"])
                 for r in self._conn.execute(
                     "SELECT * FROM order_lines WHERE order_id = ? ORDER BY sku_id", (order_id,))]
        return OrderRecord(order_id=o["order_id"], idempotency_key=o["idempotency_key"],
                           retailer_id=o["retailer_id"], distributor_id=o["distributor_id"],
                           status=o["status"], total_paise=o["total_paise"],
                           confirmed_at=o["confirmed_at"], lines=lines)

    def my_orders(self) -> list[OrderRecord]:
        row = self._row("get_my_orders")
        ids = [r[0] for r in self._conn.execute(
            "SELECT order_id FROM orders WHERE retailer_id = ? ORDER BY confirmed_at, order_id",
            (row["retailer_id"],))]
        return [self._record(i) for i in ids]
