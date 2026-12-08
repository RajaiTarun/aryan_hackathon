"""Text call simulator: talk to the agent as a retailer from the terminal.

Usage:
  python scripts/chat.py --retailer R063                 # outbound, via scheduler eligibility
  python scripts/chat.py --retailer R063 --inbound       # retailer-initiated (no pitch)
  python scripts/chat.py --retailer R063 --script lines.txt   # one utterance per line
Options: --db, --at 2026-11-20T17:00, --config config/demo.toml, --persist (write to the DB;
default is an in-memory copy), --force (skip scheduler eligibility; demo only, still honours DNC).
Commands while chatting: /stop (cancel summary playback), /cart, /quit.
The simulated client reports playback_finished automatically after each summary.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.business.catalogue import Catalogue  # noqa: E402
from app.business.errors import BusinessError  # noqa: E402
from app.business.sessions import SessionManager  # noqa: E402
from app.clock import IST, SimClock  # noqa: E402
from app.config import build_interpreter, load_config  # noqa: E402
from app.conversation.controller import ConversationController  # noqa: E402
from app.domain.money import format_inr  # noqa: E402
from app.scheduling.policy import ContactPolicy  # noqa: E402
from app.scheduling.scheduler import Scheduler  # noqa: E402
from app.storage.db import connect  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--retailer", required=True)
    ap.add_argument("--inbound", action="store_true")
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "marico.db")
    ap.add_argument("--at", default="2026-11-20T17:00")
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "demo.toml")
    ap.add_argument("--script", type=Path)
    ap.add_argument("--persist", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    if args.persist:
        conn = connect(args.db)
    else:
        conn = sqlite3.connect(":memory:", isolation_level=None)
        connect(args.db).backup(conn)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
    clock = SimClock(datetime.fromisoformat(args.at).replace(tzinfo=IST))
    config = load_config(args.config)
    catalogue, sessions = Catalogue(conn), SessionManager(conn, clock)
    row = conn.execute("SELECT contact_id FROM retailers WHERE retailer_id = ?",
                       (args.retailer,)).fetchone()
    if row is None:
        print(f"unknown retailer {args.retailer}")
        return 2
    try:
        if args.inbound:
            ctx = sessions.start_inbound(row["contact_id"])
        elif args.force:
            ctx = sessions.start_outbound(row["contact_id"])
        else:
            policy = ContactPolicy(ai_languages=frozenset(config.ai_languages))
            ctx = Scheduler(conn, clock, policy).start_call(args.retailer, sessions)
    except BusinessError as exc:
        print(f"call not started: {exc}")
        return 1

    controller = ConversationController(conn, clock, catalogue, sessions, ctx.session_id,
                                        build_interpreter(config.llm))
    print(f"[{ctx.mode} call to {args.retailer} at {clock.iso()}, interpreter={config.llm.provider}]")
    show(controller, controller.opening())
    lines = args.script.read_text(encoding="utf-8").splitlines() if args.script else None
    while not controller.closed:
        if lines is not None:
            if not lines:
                break
            text = lines.pop(0).strip()
            print(f"RETAILER> {text}")
        else:
            try:
                text = input("RETAILER> ").strip()
            except EOFError:
                break
        if not text:
            continue
        if text == "/quit":
            break
        if text == "/cart":
            cart = controller._cart()
            print(cart.model_dump_json(indent=1) if cart else "(no cart)")
            continue
        if text == "/stop" and controller.summary:
            s = controller.summary
            show(controller, controller.playback_cancelled(s.utterance_id, s.generation))
            continue
        show(controller, controller.handle(text))
    print(f"[call ended: outcome={controller.outcome}]")
    return 0


def show(controller: ConversationController, turn) -> None:
    if turn.reply:
        print(f"AGENT   [{turn.state.value}] {turn.reply}")
    if turn.events:
        print(f"        events: {', '.join(turn.events)}")
    if turn.cart and turn.cart.lines:
        print("        cart: " + "; ".join(f"{l.display_name} x{l.quantity}" for l in turn.cart.lines)
              + f" = {format_inr(turn.cart.total_paise)} (v{turn.cart.version})")
    if turn.summary:  # simulated client: playback runs to completion
        done = controller.playback_finished(turn.summary.utterance_id, turn.summary.generation)
        print(f"        [summary playback finished -> {done.state.value}]")


if __name__ == "__main__":
    raise SystemExit(main())
