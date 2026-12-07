"""Shared typed contracts (plan V5 §4.2). Frozen so tools cannot mutate shared facts."""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict

Mode = Literal["outbound_sales", "inbound_assistance"]
Role = Literal["retailer", "distributor", "admin"]


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Product(Frozen):
    sku_id: str
    brand: str
    product_name: str
    pack_size: str
    category: str
    billing_price_paise: int
    mrp_paise: int
    selling_unit: str
    moq_units: int
    pack_amount: float | None = None  # normalised: ml for liquids, g for solids
    pack_unit: Literal["ml", "g"] | None = None

    @property
    def display_name(self) -> str:
        return f"{self.product_name} {self.pack_size}"


class StockStatus(str, Enum):
    AVAILABLE = "available"
    LOW = "low"
    OUT_OF_STOCK = "out_of_stock"


class StockLevel(Frozen):
    sku_id: str
    available_units: int
    status: StockStatus
    as_of: str


class SessionContext(Frozen):
    session_id: str
    mode: Mode
    role: Role
    retailer_id: str | None
    distributor_id: str | None
    language: str
    identity_verified: bool
    state: str


class GreetingInfo(Frozen):
    """The only facts available before identity is verified."""

    retailer_name: str
    language: str


class RetailerContext(Frozen):
    retailer_id: str
    name: str
    city: str
    outlet_type: str
    segment: str
    language: str
    preferred_brands: list[str]
    purchase_frequency_days: int
    typical_order_value_paise: int
    cross_sell_hint: str
    window_start_min: int
    window_end_min: int


class HistoryItem(Frozen):
    sku_id: str
    display_name: str
    order_date: date
    days_since_order: int
    last_qty: int
    previous_qty: int
    avg_monthly_qty: int


class QuoteIssue(str, Enum):
    OUT_OF_STOCK = "out_of_stock"
    EXCEEDS_STOCK = "exceeds_stock"
    BELOW_MOQ = "below_moq"
    INVALID_QUANTITY = "invalid_quantity"


class Quote(Frozen):
    sku_id: str
    display_name: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int
    available_units: int
    moq_units: int
    feasible: bool
    issues: list[QuoteIssue]
    max_feasible_quantity: int  # 0 when nothing can be ordered


class ResolveStatus(str, Enum):
    RESOLVED = "resolved"
    AMBIGUOUS = "ambiguous"
    PACK_UNAVAILABLE = "pack_unavailable"
    NOT_FOUND = "not_found"


class Ambiguity(str, Enum):
    PACK = "pack"        # same product, different pack sizes
    VARIANT = "variant"  # different products


class ResolveResult(Frozen):
    status: ResolveStatus
    sku_id: str | None = None
    candidates: list[str] = []
    ambiguity: Ambiguity | None = None
    suggested_sku_id: str | None = None   # a hint to confirm, never to auto-add
    assumed_line: str | None = None       # e.g. "Parachute Coconut Oil" when only brand was said
    requested_pack: str | None = None     # normalised pack the speaker asked for


# --------------------------------------------------------------------------- cart / orders (Step 3)


class CartLine(Frozen):
    sku_id: str
    display_name: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int


class Cart(Frozen):
    draft_id: str | None
    version: int
    lines: list[CartLine]
    total_paise: int


class EditOutcome(str, Enum):
    APPLIED = "applied"
    REJECTED = "rejected"      # infeasible (stock/MOQ/quantity); cart unchanged
    NO_CHANGE = "no_change"


class EditResult(Frozen):
    outcome: EditOutcome
    cart: Cart
    quote: Quote | None = None
    reason: str = ""


class SummaryStatus(str, Enum):
    READY = "ready"            # summary created and is now playing
    EMPTY_CART = "empty_cart"
    INFEASIBLE = "infeasible"  # some line no longer feasible; fix before summarising


class SummaryResult(Frozen):
    status: SummaryStatus
    utterance_id: str | None = None
    generation: int | None = None
    cart_version: int | None = None
    lines: list[CartLine] = []
    total_paise: int = 0
    problems: list[Quote] = []


class PlaybackOutcome(str, Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class PlaybackResult(Frozen):
    outcome: PlaybackOutcome
    reason: str = ""


class ConfirmOutcome(str, Enum):
    COMMITTED = "committed"
    ALREADY_COMMITTED = "already_committed"      # idempotent retry; no new order
    NO_SUMMARY = "no_summary"
    SUMMARY_NOT_FINISHED = "summary_not_finished"  # early "yes" during playback
    SUMMARY_INVALIDATED = "summary_invalidated"    # cancelled, superseded or stale
    STOCK_CHANGED = "stock_changed"
    PRICE_CHANGED = "price_changed"


class OrderLineRecord(Frozen):
    sku_id: str
    product: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int


class OrderRecord(Frozen):
    """Structured order as sent to the (simulated) distributor integration."""

    order_id: str
    idempotency_key: str
    retailer_id: str
    distributor_id: str
    status: str
    total_paise: int
    confirmed_at: str
    lines: list[OrderLineRecord]


class ConfirmResult(Frozen):
    outcome: ConfirmOutcome
    order: OrderRecord | None = None
    reason: str = ""
