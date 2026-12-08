"""CPU recommendation policy (plan V5 §8.10, with the workbook-review corrections).

Data limits this policy respects (verified in scripts/profile_workbook.py):
- Purchase_Frequency_Days is retailer-level cadence; Average_Monthly_Quantity is a SKU-level
  rate. They are never multiplied together. SKU urgency uses the SKU's implied reorder
  interval (30 x last qty / monthly qty) instead.
- Suggested quantity = round-half-up mean of last and previous orders; low/high = min/max of
  those two (per-order units only). Retailer-stated need and stock always override it.
- Cohort affinity in this synthetic matrix is near-uniform, so the workbook's own
  per-retailer Cross_Sell_Opportunity hint is preferred; peer prevalence is a fallback
  restricted to the retailer's preferred brands.
Nothing here is a demand forecast, stockout probability or acceptance model.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.business.scope import RetailerScope
from app.business.sessions import audit
from app.recommendation.cohorts import peer_ranked_skus

POLICY_VERSION = "v1-own-history"
MAX_PRIMARY = 3
REJECTION_COOLDOWN = timedelta(days=30)

QuantityMode = Literal["conservative", "standard", "generous"]


class Kind(str, Enum):
    REPLENISH = "replenish"
    CROSS_SELL = "cross_sell"
    TRADE_UP = "trade_up"


class ReasonCode(str, Enum):
    CADENCE_OVERDUE = "cadence_overdue"            # SKU elapsed days >= implied interval
    OWN_HISTORY_QUANTITY = "own_history_quantity"  # quantity from own last/previous orders
    STOCK_CAPPED = "stock_capped"                  # suggestion reduced to available stock
    LOW_STOCK = "low_stock"                        # distributor stock is low
    PREFERRED_BRAND = "preferred_brand"
    RETAILER_HINT = "retailer_hint"                # workbook Cross_Sell_Opportunity
    NEW_TO_ASSORTMENT = "new_to_assortment"        # not in own purchase history
    POPULAR_SIMILAR_OUTLETS = "popular_similar_outlets"  # safe cohort fallback, no numbers


class SuppressReason(str, Enum):
    OUT_OF_STOCK = "out_of_stock"
    REJECTED_RECENTLY = "rejected_recently"
    ALREADY_IN_CART = "already_in_cart"
    BASKET_GUIDE = "basket_guide"
    NOT_DUE = "not_due"


class Recommendation(BaseModel):
    model_config = ConfigDict(frozen=True)

    sku_id: str
    display_name: str
    brand: str
    kind: Kind
    proposed_units: int | None        # None: ask the retailer (no own history to size it)
    unit_price_paise: int
    available_units: int
    urgency: float | None
    reason_codes: list[ReasonCode]
    facts: dict[str, int | float | str]  # own-retailer facts backing the reasons only
    requires_confirmation: bool = True  # a suggestion is never an order

    def speakable(self) -> dict:
        """Compact payload allowed into the model context (no peer data, no diagnostics)."""
        return {"sku_id": self.sku_id, "product": self.display_name, "kind": self.kind.value,
                "units": self.proposed_units, "unit_price_paise": self.unit_price_paise,
                "reasons": [r.value for r in self.reason_codes]}


class Suppressed(BaseModel):
    model_config = ConfigDict(frozen=True)
    sku_id: str
    kind: Kind
    reason: SuppressReason


class RecommendationSet(BaseModel):
    model_config = ConfigDict(frozen=True)
    policy_version: str
    as_of: str
    quantity_mode: QuantityMode
    primary: list[Recommendation]
    cross_sell: Recommendation | None
    suppressed: list[Suppressed]


# Workbook hint -> catalogue mapping (exact hint strings from Retailer_Preferences).
HINT_GOLD = "Saffola Gold replenishment"
HINT_TRADE_UP = "Parachute 200 ml to 500 ml trade-up"
HINT_OATS = "Saffola Oats cross-sell"
HINT_PERSONAL_CARE = "Livon / Set Wet personal care cross-sell"
HINT_NONE = "No clear opportunity"
HINT_SKUS: dict[str, list[str]] = {
    HINT_GOLD: ["P006", "P007"],
    HINT_OATS: ["P009", "P010", "P011"],
    HINT_PERSONAL_CARE: ["P012", "P013", "P014", "P015"],
}
TRADE_UP_FROM, TRADE_UP_TO = "P002", "P001"


def base_quantity(last: int, previous: int) -> int:
    """Round-half-up mean of the last two orders (non-negative integers)."""
    return (last + previous + 1) // 2


def implied_interval_days(last: int, avg_monthly: int) -> float | None:
    if last <= 0 or avg_monthly <= 0:
        return None
    return 30.0 * last / avg_monthly


class RecommendationService(RetailerScope):
    """Recommendations for the session's own retailer. No identity arguments."""

    def _rejected_recently(self, retailer_id: str) -> set[str]:
        since = (self._clock.now() - REJECTION_COOLDOWN).isoformat(timespec="seconds")
        return {r[0] for r in self._conn.execute(
            "SELECT DISTINCT sku_id FROM recommendation_events WHERE retailer_id = ? "
            "AND kind = 'rejected' AND at > ?", (retailer_id, since))}

    def _cart_skus(self) -> set[str]:
        return {r[0] for r in self._conn.execute(
            "SELECT l.sku_id FROM draft_lines l JOIN drafts d USING (draft_id) "
            "WHERE d.session_id = ? AND d.status = 'open'", (self.session_id,))}

    def _last_captured(self, retailer_id: str) -> dict[str, date]:
        return {sku: datetime.fromisoformat(at).date() for sku, at in self._conn.execute(
            "SELECT l.sku_id, MAX(o.confirmed_at) FROM order_lines l JOIN orders o USING (order_id) "
            "WHERE o.retailer_id = ? GROUP BY l.sku_id", (retailer_id,))}

    def recommend(self, quantity_mode: QuantityMode = "standard") -> RecommendationSet:
        row = self._row("recommend_for_me")
        rid = row["retailer_id"]
        ctx = self.context()
        stock = {s.sku_id: s for s in self.stock()}
        rejected = self._rejected_recently(rid)
        in_cart = self._cart_skus()
        captured = self._last_captured(rid)
        today = self._clock.today()
        brands = set(ctx.preferred_brands)
        history = {h.sku_id: h for h in self.history()}
        suppressed: list[Suppressed] = []

        # ---------------------------------------------------------- primary (replenishment)
        candidates = []
        for sku, h in history.items():
            interval = implied_interval_days(h.last_qty, h.avg_monthly_qty)
            last_date = max(h.order_date, captured.get(sku, date.min))
            days = (today - last_date).days
            urgency = None if interval is None else days / interval
            if urgency is None or urgency < 1:
                continue
            if sku in in_cart:
                suppressed.append(Suppressed(sku_id=sku, kind=Kind.REPLENISH,
                                             reason=SuppressReason.ALREADY_IN_CART))
                continue
            if sku in rejected:
                suppressed.append(Suppressed(sku_id=sku, kind=Kind.REPLENISH,
                                             reason=SuppressReason.REJECTED_RECENTLY))
                continue
            product = self._catalogue.get(sku)
            if stock[sku].available_units < product.moq_units:
                suppressed.append(Suppressed(sku_id=sku, kind=Kind.REPLENISH,
                                             reason=SuppressReason.OUT_OF_STOCK))
                continue
            candidates.append((urgency, sku, h, interval, days))

        brand_rank = {b: i for i, b in enumerate(ctx.preferred_brands)}
        candidates.sort(key=lambda c: (-c[0], brand_rank.get(self._catalogue.get(c[1]).brand, 99), c[1]))

        primary: list[Recommendation] = []
        running = 0
        for urgency, sku, h, interval, days in candidates:
            product = self._catalogue.get(sku)
            low, high = min(h.last_qty, h.previous_qty), max(h.last_qty, h.previous_qty)
            base = base_quantity(h.last_qty, h.previous_qty)
            wanted = {"conservative": low, "standard": base, "generous": high}[quantity_mode]
            available = stock[sku].available_units
            units = max(product.moq_units, min(wanted, available))
            value = units * product.billing_price_paise
            if len(primary) >= MAX_PRIMARY or (primary and running >= ctx.typical_order_value_paise):
                suppressed.append(Suppressed(sku_id=sku, kind=Kind.REPLENISH,
                                             reason=SuppressReason.BASKET_GUIDE))
                continue
            reasons = [ReasonCode.CADENCE_OVERDUE, ReasonCode.OWN_HISTORY_QUANTITY]
            if units < wanted:
                reasons.append(ReasonCode.STOCK_CAPPED)
            if stock[sku].status.value == "low":
                reasons.append(ReasonCode.LOW_STOCK)
            if product.brand in brands:
                reasons.append(ReasonCode.PREFERRED_BRAND)
            if ctx.cross_sell_hint == HINT_GOLD and sku in HINT_SKUS[HINT_GOLD]:
                reasons.append(ReasonCode.RETAILER_HINT)
            primary.append(Recommendation(
                sku_id=sku, display_name=product.display_name, brand=product.brand,
                kind=Kind.REPLENISH, proposed_units=units,
                unit_price_paise=product.billing_price_paise, available_units=available,
                urgency=round(urgency, 3), reason_codes=reasons,
                facts={"days_since_order": days, "implied_interval_days": round(interval, 1),
                       "last_qty": h.last_qty, "previous_qty": h.previous_qty,
                       "suggested_before_stock": wanted}))
            running += value

        # ---------------------------------------------------------- one cross-sell / trade-up
        cross = self._cross_sell(rid, ctx, history, stock, rejected, in_cart, brands, suppressed)
        return RecommendationSet(policy_version=POLICY_VERSION, as_of=self._clock.iso(),
                                 quantity_mode=quantity_mode, primary=primary, cross_sell=cross,
                                 suppressed=suppressed)

    def _cross_sell(self, rid, ctx, history, stock, rejected, in_cart, brands, suppressed):
        def usable(sku: str, kind: Kind) -> bool:
            product = self._catalogue.get(sku)
            for cond, reason in ((sku in in_cart, SuppressReason.ALREADY_IN_CART),
                                 (sku in rejected, SuppressReason.REJECTED_RECENTLY),
                                 (stock[sku].available_units < product.moq_units,
                                  SuppressReason.OUT_OF_STOCK)):
                if cond:
                    suppressed.append(Suppressed(sku_id=sku, kind=kind, reason=reason))
                    return False
            return True

        def make(sku: str, kind: Kind, reasons: list[ReasonCode]) -> Recommendation:
            product = self._catalogue.get(sku)
            if product.brand in brands and ReasonCode.PREFERRED_BRAND not in reasons:
                reasons = reasons + [ReasonCode.PREFERRED_BRAND]
            return Recommendation(
                sku_id=sku, display_name=product.display_name, brand=product.brand, kind=kind,
                proposed_units=None, unit_price_paise=product.billing_price_paise,
                available_units=stock[sku].available_units, urgency=None, reason_codes=reasons,
                facts={"hint": ctx.cross_sell_hint})

        hint = ctx.cross_sell_hint
        if hint == HINT_TRADE_UP and TRADE_UP_FROM in history and TRADE_UP_TO not in history:
            if usable(TRADE_UP_TO, Kind.TRADE_UP):
                return make(TRADE_UP_TO, Kind.TRADE_UP, [ReasonCode.RETAILER_HINT])
            return None
        if hint in HINT_SKUS:
            new = [s for s in HINT_SKUS[hint] if s not in history]
            for sku in sorted(new, key=lambda s: (self._catalogue.get(s).brand not in brands, s)):
                if usable(sku, Kind.CROSS_SELL):
                    return make(sku, Kind.CROSS_SELL,
                                [ReasonCode.RETAILER_HINT, ReasonCode.NEW_TO_ASSORTMENT])
            return None
        if hint == HINT_NONE:
            ranked, _ = peer_ranked_skus(self._conn, rid)
            for sku in ranked:
                if sku in history or self._catalogue.get(sku).brand not in brands:
                    continue
                if usable(sku, Kind.CROSS_SELL):
                    return make(sku, Kind.CROSS_SELL, [ReasonCode.POPULAR_SIMILAR_OUTLETS,
                                                       ReasonCode.NEW_TO_ASSORTMENT])
        return None

    def record_feedback(self, sku_id: str, kind: Literal["offered", "accepted", "rejected"]) -> None:
        """Log an offer outcome. A rejection suppresses that SKU's suggestions for 30 days."""
        row = self._row("record_recommendation_feedback")
        if kind not in ("offered", "accepted", "rejected"):
            raise ValueError(f"unknown feedback kind {kind!r}")
        self._catalogue.get(sku_id)
        self._conn.execute(
            "INSERT INTO recommendation_events (retailer_id, session_id, sku_id, kind, at) "
            "VALUES (?,?,?,?,?)", (row["retailer_id"], self.session_id, sku_id, kind, self._clock.iso()))
        if kind == "rejected":
            audit(self._conn, self._clock, self.session_id, "recommendation_rejected", sku_id)
