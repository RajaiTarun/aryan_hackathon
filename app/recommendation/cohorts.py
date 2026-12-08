"""Privacy-safe peer prevalence (plan V5 §8.8). Backend-only; never sent to the model.

A SKU's prevalence among similar outlets may be used as a *fallback* signal only when the
cohort has >= MIN_PEERS contributing retailers excluding the target, and >= MIN_SUPPORT of
those peers bought the SKU. Callers receive a ranked SKU list; counts stay internal and
are never spoken. Group thresholds are a safeguard, not formal anonymity.
"""

from __future__ import annotations

import sqlite3

MIN_PEERS = 10
MIN_SUPPORT = 10


def _prevalence(conn: sqlite3.Connection, retailer_id: str, cohort_sql: str,
                params: tuple) -> list[tuple[str, int, int]]:
    peers = [r[0] for r in conn.execute(cohort_sql, params) if r[0] != retailer_id]
    if len(peers) < MIN_PEERS:
        return []
    marks = ",".join("?" * len(peers))
    rows = conn.execute(
        f"SELECT sku_id, COUNT(DISTINCT retailer_id) FROM purchase_history "
        f"WHERE retailer_id IN ({marks}) GROUP BY sku_id", peers).fetchall()
    return [(sku, support, len(peers)) for sku, support in rows if support >= MIN_SUPPORT]


def peer_ranked_skus(conn: sqlite3.Connection, retailer_id: str) -> tuple[list[str], str | None]:
    """SKUs ranked by safe prevalence among the same outlet type, else among all retailers.

    Returns (ranked SKU IDs, cohort label) or ([], None) if no safe cohort exists.
    """
    outlet = conn.execute("SELECT outlet_type FROM retailers WHERE retailer_id = ?",
                          (retailer_id,)).fetchone()
    if outlet is None:
        return [], None
    for label, sql, params in (
        ("outlet_type", "SELECT retailer_id FROM retailers WHERE outlet_type = ?", (outlet[0],)),
        ("all_retailers", "SELECT retailer_id FROM retailers", ()),
    ):
        rows = _prevalence(conn, retailer_id, sql, params)
        if rows:
            rows.sort(key=lambda r: (-r[1] / r[2], r[0]))
            return [r[0] for r in rows], label
    return [], None


def sku_has_safe_support(conn: sqlite3.Connection, retailer_id: str, sku_id: str) -> bool:
    ranked, _ = peer_ranked_skus(conn, retailer_id)
    return sku_id in ranked
