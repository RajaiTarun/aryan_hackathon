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
