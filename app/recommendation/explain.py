"""Explanation fidelity (plan V5 §8.10): every emitted reason must be true of the data.

Re-derives each reason code directly from SQLite, independently of the policy's code path.
explanation_fidelity = supported reason codes / emitted reason codes.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict

from app.business.catalogue import LOW_STOCK_MAX_UNITS
from app.clock import SimClock
from app.recommendation.cohorts import sku_has_safe_support
from app.recommendation.policy import (
    HINT_SKUS,
    HINT_TRADE_UP,
    TRADE_UP_TO,
    ReasonCode,
    Recommendation,
    RecommendationSet,
)


class FidelityReport(BaseModel):
    model_config = ConfigDict(frozen=True)
    emitted: int
    supported: int
    unsupported: list[tuple[str, str]]  # (sku_id, reason or fact name)

    @property
    def fidelity(self) -> float:
        return 1.0 if self.emitted == 0 else self.supported / self.emitted


def audit_explanations(conn: sqlite3.Connection, clock: SimClock, retailer_id: str,
                       recs: RecommendationSet) -> FidelityReport:
    distributor = conn.execute("SELECT distributor_id FROM retailers WHERE retailer_id = ?",
                               (retailer_id,)).fetchone()[0]
    hint = conn.execute("SELECT cross_sell_hint FROM retailer_preferences WHERE retailer_id = ?",
                        (retailer_id,)).fetchone()[0]
    brands = {r[0] for r in conn.execute(
        "SELECT brand FROM retailer_brand_preferences WHERE retailer_id = ?", (retailer_id,))}

    emitted = supported = 0
    unsupported: list[tuple[str, str]] = []

    def check(rec: Recommendation) -> None:
        nonlocal emitted, supported
        hist = conn.execute("SELECT * FROM purchase_history WHERE retailer_id = ? AND sku_id = ?",
                            (retailer_id, rec.sku_id)).fetchone()
        available = conn.execute(
            "SELECT available_units FROM distributor_inventory WHERE distributor_id = ? AND sku_id = ?",
            (distributor, rec.sku_id)).fetchone()[0]
        brand = conn.execute("SELECT brand FROM products WHERE sku_id = ?", (rec.sku_id,)).fetchone()[0]
        captured = conn.execute(
            "SELECT MAX(o.confirmed_at) FROM order_lines l JOIN orders o USING (order_id) "
            "WHERE o.retailer_id = ? AND l.sku_id = ?", (retailer_id, rec.sku_id)).fetchone()[0]

        def days_since() -> int | None:
            if hist is None:
                return None
            last = date.fromisoformat(hist["order_date"])
            if captured:
                last = max(last, datetime.fromisoformat(captured).date())
            return (clock.today() - last).days

        for code in rec.reason_codes:
            emitted += 1
            ok = False
            if code == ReasonCode.CADENCE_OVERDUE and hist is not None and hist["avg_monthly_qty"] > 0:
                interval = 30.0 * hist["last_qty"] / hist["avg_monthly_qty"]
                ok = days_since() / interval >= 1 and abs(days_since() / interval - rec.urgency) < 1e-3
            elif code == ReasonCode.OWN_HISTORY_QUANTITY and hist is not None:
                lo, hi = sorted((hist["last_qty"], hist["previous_qty"]))
                base = (hist["last_qty"] + hist["previous_qty"] + 1) // 2
                wanted = rec.facts.get("suggested_before_stock")
                ok = wanted in (lo, base, hi) and rec.proposed_units == min(wanted, available)
            elif code == ReasonCode.STOCK_CAPPED:
                ok = rec.proposed_units == available < rec.facts.get("suggested_before_stock", -1)
            elif code == ReasonCode.LOW_STOCK:
                ok = 0 < available <= LOW_STOCK_MAX_UNITS
            elif code == ReasonCode.PREFERRED_BRAND:
                ok = brand in brands
            elif code == ReasonCode.RETAILER_HINT:
                ok = rec.sku_id in HINT_SKUS.get(hint, []) or (hint == HINT_TRADE_UP and rec.sku_id == TRADE_UP_TO)
            elif code == ReasonCode.NEW_TO_ASSORTMENT:
                ok = hist is None
            elif code == ReasonCode.POPULAR_SIMILAR_OUTLETS:
                ok = hist is None and sku_has_safe_support(conn, retailer_id, rec.sku_id)
            if ok:
                supported += 1
            else:
                unsupported.append((rec.sku_id, code.value))

        # Numeric facts must match the source exactly (counted as unsupported statements).
        if hist is not None and "last_qty" in rec.facts:
            for name, actual in (("last_qty", hist["last_qty"]), ("previous_qty", hist["previous_qty"]),
                                 ("days_since_order", days_since())):
                if rec.facts.get(name) != actual:
                    unsupported.append((rec.sku_id, f"fact:{name}"))
        if rec.available_units != available:
            unsupported.append((rec.sku_id, "fact:available_units"))

    for rec in recs.primary + ([recs.cross_sell] if recs.cross_sell else []):
        check(rec)
    return FidelityReport(emitted=emitted, supported=supported, unsupported=unsupported)
