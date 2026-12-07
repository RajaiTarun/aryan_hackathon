"""Simulated distributor integration: drain the transactional outbox as JSON lines.

A real adapter would POST each payload to the distributor OMS with the order's
idempotency key and mark it exported only after acknowledgement.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app.clock import SimClock


def export_pending(conn: sqlite3.Connection, clock: SimClock, out_path: Path) -> int:
    """Append not-yet-exported orders to ``out_path`` (JSONL) and mark them exported."""
    rows = conn.execute("SELECT order_id, payload_json FROM distributor_outbox "
                        "WHERE exported_at IS NULL ORDER BY created_at, order_id").fetchall()
    if not rows:
        return 0
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a", encoding="utf-8") as handle:
        for r in rows:
            handle.write(json.dumps(json.loads(r["payload_json"]), sort_keys=True) + "\n")
    conn.executemany("UPDATE distributor_outbox SET exported_at = ? WHERE order_id = ?",
                     [(clock.iso(), r["order_id"]) for r in rows])
    return len(rows)
