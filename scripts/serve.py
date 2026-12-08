"""Run the browser demo: call simulator + operator view on http://127.0.0.1:8000

Usage:
  python scripts/serve.py --config config/ollama.toml          # full voice (STT + LLM + TTS)
  python scripts/serve.py --text-only                          # typed input, silent agent audio
Options: --db data/marico.db (imported source, never written), --runtime-db data/runtime.db
(the demo's working copy), --fresh (start from a clean copy), --at 2026-11-20T17:00,
--host 127.0.0.1, --port 8000, --offline (never download models: fail fast if a model is not
cached), --no-warmup.

Before serving, one warm-up pass runs TTS -> STT -> LLM so the first call is not cold, and
prints a WARNING if the LLM server is unreachable (turns would silently use the rules).

The microphone needs localhost (or HTTPS). Keep the default host: the demo admin endpoints
(reset, simulated time) have no authentication.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.clock import IST, SimClock  # noqa: E402
from app.config import build_stt, build_tts, load_config  # noqa: E402
from app.server.main import create_app  # noqa: E402
from app.server.runtime import DemoRuntime, open_runtime_db  # noqa: E402
from app.server.warmup import warm_up  # noqa: E402
from app.voice.tts import SilentTTS  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "demo.toml")
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "marico.db")
    ap.add_argument("--runtime-db", type=Path, default=ROOT / "data" / "runtime.db")
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--at", default="2026-11-20T17:00")
    ap.add_argument("--text-only", action="store_true")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--offline", action="store_true",
                    help="use cached models only (no network during the demo)")
    ap.add_argument("--no-warmup", action="store_true")
    ap.add_argument("--allow-remote", action="store_true",
                    help="bind to a non-local host anyway (no authentication: trusted networks only)")
    args = ap.parse_args(argv)

    if args.host not in ("127.0.0.1", "localhost", "::1") and not args.allow_remote:
        print("refusing to bind to a non-local host without --allow-remote (no authentication)")
        return 2
    if args.offline:   # read by huggingface_hub when the models are first imported
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    config = load_config(args.config)

    def factory() -> DemoRuntime:
        conn = open_runtime_db(args.db, args.runtime_db, fresh=args.fresh)
        clock = SimClock(datetime.fromisoformat(args.at).replace(tzinfo=IST))
        if args.text_only:
            stt, confidence, tts = None, None, SilentTTS()
        else:
            print("loading speech models (once)...")
            stt, confidence = build_stt(config.stt)
            tts = build_tts(config.tts)
        if not args.no_warmup:
            for line in warm_up(config, stt=stt, tts=None if args.text_only else tts).lines():
                print(line)
        return DemoRuntime(conn, config, source_db=args.db, clock=clock, stt=stt, tts=tts,
                           confidence=confidence)

    import uvicorn

    print(f"open http://{args.host}:{args.port}  (config {args.config.name}, "
          f"{'text only' if args.text_only else 'voice'})")
    uvicorn.run(create_app(factory), host=args.host, port=args.port, log_level="warning",
                ws_max_size=8 * 1024 * 1024)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
