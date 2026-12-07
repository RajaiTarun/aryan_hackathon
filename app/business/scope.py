"""Session-scoped data access (plan V5 §8.5, §8.8).

No method here accepts a retailer or distributor ID: identity always comes from the
server-side session row, re-read on every call. Private retailer data requires a verified
identity; every denial is written to ``audit_events``.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from app.business.catalogue import Catalogue
from app.business.errors import AccessDenied, IdentityNotVerified, SessionClosed, UnknownSession
from app.business.sessions import audit
from app.catalogue.resolver import resolve_product
from app.clock import SimClock
from app.domain.money import line_total_paise
from app.domain.models import (
    GreetingInfo,
    HistoryItem,
    Quote,
    QuoteIssue,
    ResolveResult,
    RetailerContext,
    StockLevel,
)


class _Scope:
    role = ""

    def __init__(self, conn: sqlite3.Connection, clock: SimClock, catalogue: Catalogue,
                 session_id: str):
        self._conn = conn
        self._clock = clock
        self._catalogue = catalogue
        self.session_id = session_id

    def _row(self, action: str, *, require_verified: bool = True) -> sqlite3.Row:
        row = self._conn.execute("SELECT * FROM sessions WHERE session_id = ?",
                                 (self.session_id,)).fetchone()
        if row is None:
            raise UnknownSession(self.session_id)
        if row["closed_at"] is not None:
            self._deny(action, "session closed")
            raise SessionClosed(self.session_id)
        if row["role"] != self.role:
            self._deny(action, f"role {row['role']} not permitted")
            raise AccessDenied(f"{action} requires role {self.role}")
        if require_verified and not row["identity_verified"]:
            self._deny(action, "identity not verified")
            raise IdentityNotVerified(f"{action} requires verified identity")
        return row

    def _deny(self, action: str, reason: str) -> None:
        audit(self._conn, self._clock, self.session_id, "access_denied", action, reason)


class RetailerScope(_Scope):
    """Everything a retailer session may read. Bound to exactly one retailer."""

    role = "retailer"

    def greeting_info(self) -> GreetingInfo:
        """Only the retailer's name and language, for 'Am I speaking with ...?'."""
        row = self._row("greeting_info", require_verified=False)
        r = self._conn.execute("SELECT name FROM retailers WHERE retailer_id = ?",
                               (row["retailer_id"],)).fetchone()
        return GreetingInfo(retailer_name=r["name"], language=row["language"])

    def context(self) -> RetailerContext:
        row = self._row("get_my_context")
        r = self._conn.execute(
            "SELECT r.*, p.* FROM retailers r JOIN retailer_preferences p USING (retailer_id) "
            "WHERE r.retailer_id = ?", (row["retailer_id"],)).fetchone()
        brands = [b[0] for b in self._conn.execute(
            "SELECT brand FROM retailer_brand_preferences WHERE retailer_id = ? ORDER BY rank",
            (row["retailer_id"],))]
        return RetailerContext(
            retailer_id=r["retailer_id"], name=r["name"], city=r["city"],
            outlet_type=r["outlet_type"], segment=r["segment"], language=row["language"],
            preferred_brands=brands, purchase_frequency_days=r["purchase_frequency_days"],
            typical_order_value_paise=r["typical_order_value_paise"],
            cross_sell_hint=r["cross_sell_hint"], window_start_min=r["window_start_min"],
            window_end_min=r["window_end_min"])

    def history(self) -> list[HistoryItem]:
        row = self._row("get_my_history")
        today = self._clock.today()
        items = []
        for h in self._conn.execute(
                "SELECT * FROM purchase_history WHERE retailer_id = ? ORDER BY sku_id",
                (row["retailer_id"],)):
            order_date = date.fromisoformat(h["order_date"])
            items.append(HistoryItem(
                sku_id=h["sku_id"], display_name=self._catalogue.get(h["sku_id"]).display_name,
                order_date=order_date, days_since_order=(today - order_date).days,
                last_qty=h["last_qty"], previous_qty=h["previous_qty"],
                avg_monthly_qty=h["avg_monthly_qty"]))
        return items

    def stock(self, sku_ids: list[str] | None = None) -> list[StockLevel]:
        """Stock at this retailer's mapped distributor only."""
        row = self._row("get_mapped_stock")
        return self._catalogue.stock_for_distributor(row["distributor_id"], sku_ids)

    def resolve(self, phrase: str) -> ResolveResult:
        """Resolve a product phrase; candidates the retailer has bought are listed first."""
        row = self._row("search_catalogue")
        history = [r[0] for r in self._conn.execute(
            "SELECT sku_id FROM purchase_history WHERE retailer_id = ?", (row["retailer_id"],))]
        return resolve_product(phrase, self._catalogue.all(), history)

    def quote(self, sku_id: str, quantity: int) -> Quote:
        """Authoritative price and feasibility for one line at the mapped distributor."""
        row = self._row("quote")
        product = self._catalogue.get(sku_id)
        (level,) = self._catalogue.stock_for_distributor(row["distributor_id"], [sku_id])
        issues: list[QuoteIssue] = []
        valid_qty = isinstance(quantity, int) and not isinstance(quantity, bool) and quantity >= 1
        if not valid_qty:
            issues.append(QuoteIssue.INVALID_QUANTITY)
        if level.available_units == 0:
            issues.append(QuoteIssue.OUT_OF_STOCK)
        elif valid_qty and quantity > level.available_units:
            issues.append(QuoteIssue.EXCEEDS_STOCK)
        if valid_qty and quantity < product.moq_units:
            issues.append(QuoteIssue.BELOW_MOQ)
        qty = quantity if valid_qty else 0
        max_feasible = level.available_units if level.available_units >= product.moq_units else 0
        return Quote(
            sku_id=sku_id, display_name=product.display_name, quantity=qty,
            unit_price_paise=product.billing_price_paise,
            line_total_paise=line_total_paise(product.billing_price_paise, qty),
            available_units=level.available_units, moq_units=product.moq_units,
            feasible=not issues, issues=issues, max_feasible_quantity=max_feasible)


class DistributorScope(_Scope):
    """A distributor operator sees only its own mapped retailers and stock."""

    role = "distributor"

    def my_retailers(self) -> list[tuple[str, str]]:
        row = self._row("list_my_retailers")
        return [(r[0], r[1]) for r in self._conn.execute(
            "SELECT retailer_id, name FROM retailers WHERE distributor_id = ? ORDER BY retailer_id",
            (row["distributor_id"],))]

    def stock(self, sku_ids: list[str] | None = None) -> list[StockLevel]:
        row = self._row("get_distributor_stock")
        return self._catalogue.stock_for_distributor(row["distributor_id"], sku_ids)
