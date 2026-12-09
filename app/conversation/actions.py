"""Typed action proposals (plan V5 §4.1, §4.2 ``ActionProposal``).

An interpreter (rules or LLM) turns one retailer utterance into a short list of these.
They are proposals only: the controller resolves, validates and executes each one through
scoped services. The schema deliberately has no identity, price, stock, order-ID or free
"tool name" fields, so a model cannot assert business facts or switch retailer.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ActionType = Literal[
    "affirm",              # explicit yes / agreement to the agent's last question
    "deny",                # no / disagreement to the agent's last question
    "wrong_party",         # "this is not <retailer>", "wrong number"
    "order_item",          # set a product's quantity ("make it 15", "send 10 Parachute 500 ml")
    "add_item",            # add to an existing quantity ("5 more")
    "remove_item",         # remove a product from the order
    "vague_quantity",      # "a few more than last time", "same as last time"
    "finish_order",        # "that's all", "bas itna hi"
    "ask_price",
    "ask_stock",
    "ask_recommendation",  # "what should I order?"
    "callback",            # agreed time to call back
    "busy",                # busy, no time given
    "decline",             # not interested
    "no_need",             # stocked up / nothing needed now
    "do_not_call",
    "complaint",
    "human_request",
    "discount_request",
    "market_insight",      # competitor promotion, local demand signal
    "switch_language",
    "smalltalk",
    "unclear",
]

Unit = Literal["piece", "box", "dozen", "litre", "ml", "kg", "g"]
ComplaintCategory = Literal["wrong_quantity", "wrong_product", "damaged", "delivery", "quality",
                            "billing", "other"]
InsightKind = Literal["competitor_promotion", "demand_signal", "stock_position", "local_event",
                      "other"]
Language = Literal["Hindi", "English", "Tamil", "Telugu", "Kannada", "Malayalam", "Marathi",
                   "Gujarati", "Bengali", "Odia", "Assamese"]

ACTION_TYPES: tuple[str, ...] = ActionType.__args__  # type: ignore[attr-defined]


class ActionProposal(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    type: ActionType
    sku_hint: str | None = Field(default=None, max_length=80)   # spoken product phrase
    quantity: int | None = Field(default=None, ge=0, le=100_000)
    unit: Unit | None = None
    relative: Literal["more", "less", "same"] | None = None      # vague_quantity only
    language: Language | None = None                              # switch_language only
    category: ComplaintCategory | None = None
    insight_kind: InsightKind | None = None
    text: str | None = Field(default=None, max_length=300)       # retailer's words, stored as data
    day: Literal["today", "tomorrow"] | None = None
    hour: int | None = Field(default=None, ge=0, le=23)           # 24-hour clock
    minute: int = Field(default=0, ge=0, le=59)
    qualifier: Literal["at", "after"] = "at"
    in_minutes: int | None = Field(default=None, ge=1, le=7 * 24 * 60)


class Interpretation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    language: Language | None = None   # language the retailer spoke this turn, if clear
    actions: list[ActionProposal] = Field(default_factory=list, max_length=6)
    source: Literal["rules", "llm", "fallback", "stt_gate", "privacy_guard"] = "rules"
    error: str | None = None            # why an LLM interpretation fell back, for the log


class DialogueView(BaseModel):
    """The only conversation context an interpreter receives (own data, no IDs)."""

    model_config = ConfigDict(frozen=True)

    state: str
    language: str
    last_agent_text: str = ""
    pending: str | None = None            # what the agent is waiting for, e.g. "choose_pack"
    options: list[str] = []               # product names the agent just offered
    cart: list[str] = []                  # "Parachute Coconut Oil 500 ml x 10"
