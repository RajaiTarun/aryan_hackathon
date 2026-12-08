"""Record your own voice for the fixed voice fixtures (real microphone speech, plan V5 §9.2).

Usage: python scripts/record_fixtures.py --speaker tester1 [--groups fixtures,call,heldout,fresh]
Saves results/voice_fixtures/<speaker>/<ID>.wav (16 kHz mono). WAVs are git-ignored; they
are synthetic test speech by consenting team members only. Re-run with --only F03 to redo one.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.voice.devices import record_until_enter  # noqa: E402
from app.voice.evaluate import load_fixtures  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--speaker", required=True)
    ap.add_argument("--groups", default="fixtures,call,heldout,fresh")
    ap.add_argument("--only", default="")
    args = ap.parse_args(argv)
    data = load_fixtures()
    out = ROOT / "results" / "voice_fixtures" / args.speaker
    out.mkdir(parents=True, exist_ok=True)
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    for group in args.groups.split(","):
        for f in data.get(group, []):
            if only and f["id"] not in only:
                continue
            print(f"\n{f['id']} ({f['language']}): {f['say']}")
            input("  press Enter, then speak...")
            audio = record_until_enter()
            (out / f"{f['id']}.wav").write_bytes(audio.to_wav())
            print(f"  saved {audio.duration_s:.1f}s")
    print(f"\nRecordings in {out}. Run: python scripts/voice_bench.py --audio-dir {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
