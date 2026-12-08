"""Talk to the agent with your microphone (push-to-talk) — Step 7 terminal voice client.

Usage: python scripts/voice_call.py --retailer R063 [--inbound] [--config config/demo.toml]
       [--force] [--persist] [--log results/voice_calls.jsonl]

Controls: press Enter to start talking, Enter again to stop. If you press Enter while the
agent is speaking, playback stops (a summary cut short is cancelled and must be replayed in
full before any "yes" can confirm). Type text instead of pressing Enter to send typed input.
Use headphones. Audio is not saved.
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
from app.config import build_interpreter, build_stt, build_tts, load_config  # noqa: E402
from app.conversation.controller import ConversationController  # noqa: E402
from app.scheduling.policy import ContactPolicy  # noqa: E402
from app.scheduling.scheduler import Scheduler  # noqa: E402
from app.storage.db import connect  # noqa: E402
from app.voice.devices import Player, record_until_enter  # noqa: E402
from app.voice.pipeline import VoiceSession  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--retailer", required=True)
    ap.add_argument("--inbound", action="store_true")
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "marico.db")
    ap.add_argument("--at", default="2026-11-20T17:00")
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "demo.toml")
    ap.add_argument("--persist", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--log", type=Path, default=ROOT / "results" / "voice_calls.jsonl")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    print("loading models (once)...")
    stt, confidence = build_stt(cfg.stt)
    tts = build_tts(cfg.tts)
    interpreter = build_interpreter(cfg.llm)

    if args.persist:
        conn = connect(args.db)
    else:
        conn = sqlite3.connect(":memory:", isolation_level=None)
        connect(args.db).backup(conn)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
    clock = SimClock(datetime.fromisoformat(args.at).replace(tzinfo=IST))
    sessions = SessionManager(conn, clock)
    contact = conn.execute("SELECT contact_id FROM retailers WHERE retailer_id = ?",
                           (args.retailer,)).fetchone()["contact_id"]
    try:
        if args.inbound:
            ctx = sessions.start_inbound(contact)
        elif args.force:
            ctx = sessions.start_outbound(contact)
        else:
            policy = ContactPolicy(ai_languages=frozenset(cfg.ai_languages))
            ctx = Scheduler(conn, clock, policy).start_call(args.retailer, sessions)
    except BusinessError as exc:
        print(f"call not started: {exc}")
        return 1
    controller = ConversationController(conn, clock, Catalogue(conn), sessions, ctx.session_id,
                                        interpreter)
    session = VoiceSession(controller, stt, tts, confidence=confidence)
    player = Player()

    def speak(voice) -> None:
        print(f"AGENT  [{voice.turn.state.value}] {voice.reply}")
        if voice.timings.get("first_audio_s") is not None and voice.transcript is not None:
            t = voice.timings
            print(f"       stt {t['stt_s']:.2f}s | controller {t['controller_s']:.2f}s | "
                  f"tts first {t['tts_first_s']:.2f}s | first audio {t['first_audio_s']:.2f}s")
        if voice.segments:
            player.play([s.audio for s in voice.segments])

    speak(session.start())
    while not controller.closed:
        typed = input("[Enter = talk / stop]  ").strip()
        interrupted = player.stop()
        summary = controller.summary
        if summary is not None:
            if interrupted or not player.finished_naturally:
                speak(session.on_playback_cancelled(summary.utterance_id, summary.generation))
                print("       (summary stopped before the end: it will be read again in full)")
            else:
                session.on_playback_finished(summary.utterance_id, summary.generation)
        if typed == "/quit":
            break
        if typed:
            voice = session.on_text(typed)
        else:
            audio = record_until_enter()
            voice = session.on_audio(audio)
            heard = voice.transcript.text if voice.transcript else ""
            flag = f"  [{voice.stt_problem}]" if voice.stt_problem else ""
            print(f"YOU    {heard}{flag}")
        speak(voice)
    player.wait()
    session.log.write_jsonl(args.log)
    print(f"[call ended: outcome={controller.outcome}] latency summary: {session.log.summary()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
