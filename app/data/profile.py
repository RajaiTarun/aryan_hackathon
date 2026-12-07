"""Snapshot-specific assertions for the supplied workbook (plan V5 §2, brief §3).

Every number the plan or evaluator brief cites about the data is checked here, so a
different or modified workbook fails loudly instead of silently invalidating claims.
"""

from __future__ import annotations

import itertools
import statistics
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from app.data.importer import build_records
from app.data.workbook import Workbook

EXPECTED_SNAPSHOT = date(2026, 11, 20)


@dataclass(frozen=True)
class Check:
    group: str
    name: str
    expected: Any
    actual: Any

    @property
    def ok(self) -> bool:
        return self.expected == self.actual

    def as_dict(self) -> dict:
        d = asdict(self)
        d["ok"] = self.ok
        return d


def profile(wb: Workbook) -> list[Check]:
    rec = build_records(wb)  # raises WorkbookError on structural problems
    products = {r[0]: r for r in rec["products"]}
    retailers = {r[0]: r for r in rec["retailers"]}
    prefs = {r[0]: r for r in rec["retailer_preferences"]}
    history = rec["purchase_history"]
    inventory = rec["distributor_inventory"]
    stock = {(r[0], r[1]): r[2] for r in inventory}
    snapshot = rec["_snapshot"][0][0]
    checks: list[Check] = []

    def add(group: str, name: str, expected: Any, actual: Any) -> None:
        checks.append(Check(group, name, expected, actual))

    # ---- record counts (§2 table)
    add("counts", "Retailer_Master rows", 100, len(rec["retailers"]))
    add("counts", "Product_Master rows", 20, len(rec["products"]))
    add("counts", "Purchase_History rows", 1000, len(history))
    add("counts", "Distributor_Inventory rows", 200, len(inventory))
    add("counts", "Retailer_Preferences rows", 100, len(rec["retailer_preferences"]))
    add("counts", "Call_Scenarios rows", 19, len(rec["call_scenarios"]))
    add("counts", "README entries", 9, len(wb.readme))
    add("counts", "brands", 5, len({r[1] for r in rec["products"]}))

    # ---- structure
    per_dist = Counter(r[7] for r in rec["retailers"])
    add("structure", "distributors", 10, len(per_dist))
    add("structure", "retailers per distributor", {10}, set(per_dist.values()))
    skus_per_retailer = defaultdict(set)
    for h in history:
        skus_per_retailer[h[1]].add(h[2])
    add("structure", "distinct SKUs per retailer", {10}, {len(s) for s in skus_per_retailer.values()})
    add("structure", "distinct synthetic contact IDs", 100, len({r[8] for r in rec["retailers"]}))
    add("structure", "MOQ values", {1}, {r[8] for r in rec["products"]})
    add("structure", "inventory covers every distributor x SKU", True,
        all((d, s) in stock for d in per_dist for s in products))

    # ---- inventory
    status = Counter(r[4] for r in inventory)
    add("inventory", "status counts",
        {"Available": 141, "Low stock": 43, "Out of stock": 16}, dict(status))
    add("inventory", "out-of-stock rows with zero units", 16,
        sum(1 for r in inventory if r[4] == "Out of stock" and r[2] == 0))
    add("inventory", "zero-unit rows not marked out of stock", 0,
        sum(1 for r in inventory if r[2] == 0 and r[4] != "Out of stock"))

    # ---- clock
    add("clock", "history snapshot date (order date + days since)", EXPECTED_SNAPSHOT, snapshot)
    add("clock", "inventory as-of dates", {EXPECTED_SNAPSHOT.isoformat()}, {r[5] for r in inventory})

    # ---- calling rules
    dnc = sorted(rid for rid, r in prefs.items() if r[6] == 1)
    add("calling", "do-not-call retailers", ["R001", "R025", "R082"], dnc)
    add("calling", "R001 name", "Sharma Traders", retailers["R001"][1])
    windows = Counter(f"{r[1] // 60:02d}:00-{r[2] // 60:02d}:00" for r in prefs.values())
    add("calling", "calling windows",
        {"10:00-12:00": 12, "12:00-14:00": 29, "15:00-17:00": 19, "17:00-19:00": 40}, dict(windows))
    eligible_1700 = [rid for rid, r in prefs.items() if r[1] <= 17 * 60 < r[2] and r[6] == 0]
    lang_1700 = Counter(retailers[rid][4] for rid in eligible_1700)
    add("calling", "eligible at 17:00 (window and not DNC)", 39, len(eligible_1700))
    add("calling", "Hindi / Tamil eligible at 17:00", (8, 9), (lang_1700["Hindi"], lang_1700["Tamil"]))

    # ---- languages and cohorts
    add("languages", "preferred language counts", {
        "Hindi": 30, "Tamil": 15, "Gujarati": 10, "Marathi": 10, "Telugu": 10, "Kannada": 5,
        "Malayalam": 5, "Bengali": 5, "Odia": 5, "Assamese": 5,
    }, dict(Counter(r[4] for r in rec["retailers"])))
    callable_lang = Counter(retailers[rid][4] for rid, r in prefs.items() if r[6] == 0)
    add("languages", "callable (non-DNC) Hindi / Tamil / total", (28, 15, 97),
        (callable_lang["Hindi"], callable_lang["Tamil"], sum(callable_lang.values())))
    add("cohorts", "outlet types",
        {"Kirana": 27, "General Store": 26, "Mini-mart": 25, "Provision Store": 22},
        dict(Counter(r[5] for r in rec["retailers"])))
    add("cohorts", "segments",
        {"Medium": 49, "Low": 23, "High": 16, "Rural / Semi-urban": 12},
        dict(Counter(r[6] for r in rec["retailers"])))
    add("cohorts", "cross-sell hints", {
        "No clear opportunity": 23, "Parachute 200 ml to 500 ml trade-up": 23,
        "Saffola Gold replenishment": 22, "Livon / Set Wet personal care cross-sell": 19,
        "Saffola Oats cross-sell": 13,
    }, dict(Counter(r[5] for r in prefs.values())))

    # ---- catalogue facts used in dialogue rules
    add("catalogue", "P006 Saffola Gold", ("Saffola Gold", "1 litre", 16800),
        (products["P006"][2], products["P006"][3], products["P006"][6]))
    add("catalogue", "P007 Saffola Gold", ("Saffola Gold", "5 litre", 82000),
        (products["P007"][2], products["P007"][3], products["P007"][6]))

    # ---- README discrepancies (README is wrong; we record that it still says so)
    records_text = dict(wb.readme).get("Records", "")
    add("readme", "README still claims 100 inventory rows and 20 scenarios", True,
        "100 distributor-SKU inventory rows" in records_text and "20 test scenarios" in records_text)
    unit_rule = dict(wb.readme).get("Unit rule", "")
    add("readme", "README Saffola Gold default is 1-litre packs", True,
        "10 litres = 10 units" in unit_rule)

    # ---- peer-matrix weakness (§2.2)
    buyers = Counter(h[2] for h in history)
    owned = {rid: s for rid, s in skus_per_retailer.items()}
    add("peer matrix", "buyers per SKU (min, max)", (43, 57), (min(buyers.values()), max(buyers.values())))
    joints, lifts = [], []
    n = len(retailers)
    for a, b in itertools.combinations(sorted(products), 2):
        j = sum(1 for s in owned.values() if a in s and b in s)
        joints.append(j)
        lifts.append(j * n / (buyers[a] * buyers[b]))
    add("peer matrix", "SKU pairs", 190, len(joints))
    add("peer matrix", "joint purchasers (min, max)", (13, 35), (min(joints), max(joints)))
    add("peer matrix", "pair lift (min, max) rounded", (0.60, 1.29),
        (round(min(lifts), 2), round(max(lifts), 2)))

    # ---- quantity and urgency diagnostics (§2, §8.10)
    freq = {rid: r[3] for rid, r in prefs.items()}
    last = [h[4] for h in history]
    prev = [h[5] for h in history]
    add("diagnostics", "mean last / previous qty", (9.654, 10.049),
        (round(statistics.fmean(last), 3), round(statistics.fmean(prev), 3)))
    old_proxy = [h[6] * freq[h[1]] / 30 for h in history]
    add("diagnostics", "mean old cadence-adjusted monthly proxy", 5.1892,
        round(statistics.fmean(old_proxy), 4))
    add("diagnostics", "old median equals min(last, previous)", 749,
        sum(1 for h, o in zip(history, old_proxy)
            if statistics.median([h[4], h[5], o]) == min(h[4], h[5])))
    old_ratio = [h[7] / freq[h[1]] for h in history]
    sku_ratio = [h[7] / (30 * h[4] / h[6]) for h in history if h[4] > 0 and h[6] > 0]
    add("diagnostics", "rows overdue (>=1): old SKU/cadence, implied SKU interval", (739, 509),
        (sum(r >= 1 for r in old_ratio), sum(r >= 1 for r in sku_ratio)))
    add("diagnostics", "rows strictly >2: old, implied", (329, 90),
        (sum(r > 2 for r in old_ratio), sum(r > 2 for r in sku_ratio)))
    most_recent = defaultdict(lambda: 10**9)
    for h in history:
        most_recent[h[1]] = min(most_recent[h[1]], h[7])
    add("diagnostics", "retailers overdue (most recent order / cadence >= 1)", 21,
        sum(1 for rid, d in most_recent.items() if d / freq[rid] >= 1))
    basket = defaultdict(int)
    for h in history:
        basket[h[1]] += h[4] * products[h[2]][6]
    ratios = [basket[rid] / prefs[rid][4] for rid in basket]
    add("diagnostics", "median (all last-qty basket value / typical order value)", 2.541,
        round(statistics.median(ratios), 3))
    return checks


def render(checks: list[Check]) -> str:
    lines, group = [], None
    for c in checks:
        if c.group != group:
            group = c.group
            lines.append(f"\n[{group}]")
        mark = "PASS" if c.ok else "FAIL"
        detail = f"{c.actual}" if c.ok else f"expected {c.expected!r}, got {c.actual!r}"
        lines.append(f"  {mark}  {c.name}: {detail}")
    failed = sum(not c.ok for c in checks)
    lines.append(f"\n{len(checks) - failed}/{len(checks)} checks passed")
    return "\n".join(lines)
