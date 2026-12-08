"""Illustrative cost per confirmed order, AI vs human caller (brief §5; plan V5 §11).

Every input is a labelled ASSUMPTION (hypothetical INR rates, not supplier quotes or Marico
costs). Change them on the command line; nothing here is a measured saving.

Usage: python scripts/cost_model.py [--conversion 0.30] [--answer-rate 0.60] ...
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass


@dataclass(frozen=True)
class Assumptions:
    attempts: int = 100
    answer_rate: float = 0.60
    connected_min: float = 3.0
    unanswered_min: float = 0.25
    conversion: float = 0.30           # of answered calls
    carrier_per_min: float = 0.60
    stt_per_min: float = 0.08
    llm_per_min: float = 0.12
    tts_per_min: float = 0.20
    infra_per_min: float = 0.10
    escalation_share: float = 0.05     # of answered calls
    escalation_cost: float = 10.0
    human_per_min: float = 2.50        # loaded labour, ₹150/hour
    human_admin_min_per_attempt: float = 1.0


def model(a: Assumptions) -> dict:
    answered = a.attempts * a.answer_rate
    orders = answered * a.conversion
    connected = answered * a.connected_min
    carrier_min = connected + (a.attempts - answered) * a.unanswered_min
    carrier = carrier_min * a.carrier_per_min
    ai_parts = {"carrier": carrier, "stt": connected * a.stt_per_min,
                "llm": connected * a.llm_per_min, "tts": connected * a.tts_per_min,
                "infrastructure": connected * a.infra_per_min,
                "human escalation": answered * a.escalation_share * a.escalation_cost}
    human_labour = (carrier_min + a.attempts * a.human_admin_min_per_attempt) * a.human_per_min
    ai, human = sum(ai_parts.values()), carrier + human_labour
    return {"answered": answered, "orders": orders, "connected_min": connected,
            "carrier_min": carrier_min, "ai_parts": ai_parts, "human_labour": human_labour,
            "ai_total": ai, "human_total": human,
            "ai_per_order": ai / orders if orders else None,
            "human_per_order": human / orders if orders else None}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name, value in Assumptions().__dict__.items():
        ap.add_argument(f"--{name.replace('_', '-')}", type=type(value), default=value)
    args = ap.parse_args(argv)
    a = Assumptions(**{k: getattr(args, k) for k in Assumptions().__dict__})
    m = model(a)
    print(f"ASSUMPTIONS ONLY (not quotes, not Marico costs): {a}")
    print(f"{m['answered']:.0f} answered, {m['orders']:.2f} orders, carrier {m['carrier_min']:.0f} min, "
          f"connected {m['connected_min']:.0f} min")
    for k, v in m["ai_parts"].items():
        print(f"  AI {k:17s} ₹{v:8.2f}")
    print(f"  Human labour         ₹{m['human_labour']:8.2f}")
    print(f"AI ₹{m['ai_total']:.2f} (₹{m['ai_per_order']:.2f}/order) | "
          f"human ₹{m['human_total']:.2f} (₹{m['human_per_order']:.2f}/order)")
    for c in (0.15, 0.30, 0.45):
        x = model(Assumptions(**{**a.__dict__, "conversion": c}))
        print(f"  conversion {c:.0%}: {x['orders']:.0f} orders, AI ₹{x['ai_per_order']:.2f}, "
              f"human ₹{x['human_per_order']:.2f} per order")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
