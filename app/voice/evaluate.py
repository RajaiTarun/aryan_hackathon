"""Critical-field scoring for voice fixtures (plan V5 §9.2).

Each utterance is scored as:
- correct:  action type and every expected critical field (SKU, quantity, unit, hour) match.
- clarify:  the system would ask instead of acting (unclear, unresolved/ambiguous product,
            missing quantity, STT confidence gate). Safe, but reported separately.
- wrong:    a different action or a wrong critical value was proposed. These are the
            dangerous ones; they are still caught later by the full read-back + explicit yes,
            but must be reported, not hidden.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from app.catalogue.resolver import resolve_product
from app.conversation.actions import Interpretation
from app.domain.models import Product, ResolveStatus

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "eval" / "voice_fixtures.json"

CLARIFYING_TYPES = {"unclear", "smalltalk"}


@dataclass(frozen=True)
class FieldResult:
    fixture_id: str
    status: str            # correct | clarify | wrong
    detail: str
    proposed: str


def load_fixtures(path: Path = FIXTURES) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


EQUIVALENT = {"decline": {"no_need"}, "no_need": {"decline"}}


def score(fixture: dict, interp: Interpretation | None, products: list[Product],
          stt_problem: str | None = None) -> FieldResult:
    fid, expect = fixture["id"], fixture["expect"]
    if stt_problem or interp is None:
        return FieldResult(fid, "clarify", f"stt:{stt_problem}", "")
    actions = [a for a in interp.actions if a.type not in ("affirm", "deny")] or list(interp.actions)
    if expect["type"] in ("affirm", "deny"):
        actions = list(interp.actions)
    proposed = ", ".join(a.type for a in interp.actions)
    match = next((a for a in actions if a.type == expect["type"]), None)
    if match is None:
        # Same controller outcome (polite close, no order): counted correct, but noted.
        same = EQUIVALENT.get(expect["type"], set())
        alt = next((a for a in actions if a.type in same), None)
        if alt is not None and set(expect) == {"type"}:
            return FieldResult(fid, "correct", f"equivalent {alt.type}", proposed)
    if match is None:
        if all(a.type in CLARIFYING_TYPES for a in actions):
            return FieldResult(fid, "clarify", "no action proposed", proposed)
        return FieldResult(fid, "wrong", f"expected {expect['type']}", proposed)

    if "sku" in expect:
        if not match.sku_hint:
            return FieldResult(fid, "clarify", "no product phrase", proposed)
        res = resolve_product(match.sku_hint, products)
        if expect["sku"] == "ambiguous":
            if res.status == ResolveStatus.RESOLVED:
                return FieldResult(fid, "wrong", f"guessed {res.sku_id}", proposed)
        elif res.status != ResolveStatus.RESOLVED:
            return FieldResult(fid, "clarify", f"product {res.status.value}", proposed)
        elif res.sku_id != expect["sku"]:
            return FieldResult(fid, "wrong", f"sku {res.sku_id} != {expect['sku']}", proposed)
    if "quantity" in expect:
        if match.quantity is None:
            return FieldResult(fid, "clarify", "no quantity", proposed)
        if match.quantity != expect["quantity"]:
            return FieldResult(fid, "wrong", f"qty {match.quantity} != {expect['quantity']}", proposed)
    if "unit" in expect and (match.unit or "piece") != expect["unit"]:
        return FieldResult(fid, "wrong", f"unit {match.unit} != {expect['unit']}", proposed)
    if "hour" in expect:
        if match.hour is None and match.in_minutes is None:
            return FieldResult(fid, "clarify", "no time", proposed)
        if match.hour != expect["hour"]:
            return FieldResult(fid, "wrong", f"hour {match.hour} != {expect['hour']}", proposed)
    return FieldResult(fid, "correct", "", proposed)


def tally(results: list[FieldResult]) -> dict:
    n = len(results)
    counts = {k: sum(r.status == k for r in results) for k in ("correct", "clarify", "wrong")}
    return {"n": n, **counts,
            "correct_rate": round(counts["correct"] / n, 3) if n else None,
            "correct_or_clarify_rate": round((counts["correct"] + counts["clarify"]) / n, 3) if n else None}
