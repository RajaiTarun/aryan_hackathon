"""Fill the evaluator brief's pending laptop rows from a measured laptop run.

Usage (after scripts/laptop_run.py or one_click.sh on the RTX laptop):
  python scripts/fill_brief.py                                    # results/laptop/summary.json
  python scripts/fill_brief.py --listening ok                     # a person listened: Hindi OK
  python scripts/fill_brief.py --listening issues --listening-note "Saffola mispronounced"
  python scripts/fill_brief.py --dry-run                          # print, don't write

Every number comes from the summary file; nothing is typed by hand. A run without an NVIDIA
GPU (target_laptop false) is refused: Mac numbers never go into the laptop rows. Hindi counts
as voice-verified (30/100) only if the real-speech, latency-viable and safety gates are met
AND --listening ok is given; otherwise the brief says what is missing.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIEF = ROOT / "MARICO_EVALUATOR_BRIEF_V2.md"


def replace_row(text: str, first_cell: str, new_row: str) -> str:
    pattern = re.compile(rf"^\| {re.escape(first_cell)} \|.*$", re.MULTILINE)
    if len(pattern.findall(text)) != 1:
        raise SystemExit(f"brief row not found exactly once: {first_cell!r}")
    return pattern.sub(lambda _: new_row, text)


def _gate(summary: dict, prefix: str) -> str:
    return next((g["status"] for g in summary["gates"] if g["gate"].startswith(prefix)), "not measured")


def build_rows(s: dict, listening: str | None, note: str) -> tuple[dict[str, str], str, bool]:
    machine = s.get("machine") or {}
    gpu = machine.get("gpu") or "NVIDIA GPU"
    real, synth = s.get("voice_real") or {}, s.get("voice_synthetic") or {}
    voice = real if real.get("first_audio_s") else synth
    src = "real recorded speech" if voice is real and real else "synthetic audio"
    rows: dict[str, str] = {}

    fields = real.get("critical_fields") or {}
    if fields:
        n = sum(g["n"] for g in fields.values())
        good = sum(g["correct"] for g in fields.values())
        clar = sum(g["clarify"] for g in fields.values())
        wrong = sum(g["wrong"] for g in fields.values())
        fresh = fields.get("fresh")
        fresh_txt = (f"; untouched `fresh` group {fresh['correct']} correct, {fresh['clarify']} "
                     f"clarified, {fresh['wrong']} wrong of {fresh['n']}") if fresh else ""
        rows["Supplied scenarios, **voice**"] = (
            f"| Supplied scenarios, **voice** | Real speech on the target laptop ({gpu}): critical "
            f"fields {good} correct, {clar} clarified, {wrong} wrong of {n} "
            f"(≥90% correct-or-clarify gate: {_gate(s, 'Voice, real speech')}){fresh_txt}. "
            f"Recorded call outcomes: {real.get('call_outcomes')}. Full CS01–CS19 by voice not "
            f"run separately; text results above. |")
    else:
        rows["Supplied scenarios, **voice**"] = (
            "| Supplied scenarios, **voice** | Laptop run done without real recordings: no "
            "real-speech accuracy claimed. |")

    lat = voice.get("first_audio_s") or {}
    if lat:
        rows["Median / p95 end-of-speech → first audio"] = (
            f"| Median / p95 end-of-speech → first audio | Laptop ({gpu}, {src}, "
            f"{voice.get('warm_turns')} warm turns): {lat['median']:.1f} s / {lat['p95']:.1f} s "
            f"(≤3/6 s aim: {_gate(s, 'Latency aim')}; ≤5/8 s viable: "
            f"{_gate(s, 'Latency viable')}). Stages, medians: STT "
            f"{(voice.get('stt_s') or {}).get('median')} s, understanding "
            f"{(voice.get('controller_s') or {}).get('median')} s, first TTS segment "
            f"{(voice.get('tts_first_s') or {}).get('median')} s. |")
    mem = voice.get("memory_peak") or {}
    if mem:
        vram = mem.get("vram_used_gb")
        rows["Peak RAM / VRAM"] = (
            f"| Peak RAM / VRAM | Laptop: process RSS {mem.get('process_rss_gb')} GB, system "
            f"{mem.get('system_used_gb')} GB, VRAM {vram if vram is not None else 'n/a'} GB, "
            f"swap {mem.get('swap_used_gb')} GB (gate: {_gate(s, 'Memory')}). |")

    gates_ok = all(_gate(s, p) == "met" for p in ("Voice, real speech", "Latency viable", "Safety"))
    verified = gates_ok and listening == "ok"
    missing = [x for x, ok in (("real-speech accuracy gate", _gate(s, "Voice, real speech") == "met"),
                               ("viable latency gate", _gate(s, "Latency viable") == "met"),
                               ("safety gate", _gate(s, "Safety") == "met"),
                               ("listening check", listening == "ok")) if not ok]
    coverage = ("**30/100 (Hindi), verified on the target laptop**" if verified else
                f"**0/100**: not yet verified ({', '.join(missing)} outstanding)")
    listen_txt = {"ok": "listening check: Hindi intelligible",
                  "issues": f"listening check found issues: {note or 'see notes'}"}.get(
        listening or "", "listening check not done")
    rows["Languages"] = (
        "| Languages | Hindi routed to AI (30/100 retailers); English as an in-call switch. Tamil, "
        "Telugu, Marathi, Gujarati, Malayalam, Kannada, Bengali and Assamese → human queue "
        "(Whisper covers them, but there are no templates or voices). Odia is unsupported. "
        f"Voice-verified coverage: {coverage}; {listen_txt}. `results/language_matrix.md`. |")

    status = (f"**Status, {s['when'][:10]}:** the prototype is built, its text behaviour is "
              "measured, the demo is rehearsed end to end, and the target-laptop run is done "
              f"({gpu}; `results/laptop/summary.md`). Section 6 gives the measured results; "
              "development-Mac numbers are labelled as such.")
    return rows, status, verified


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--summary", type=Path, default=ROOT / "results" / "laptop" / "summary.json")
    ap.add_argument("--listening", choices=("ok", "issues"))
    ap.add_argument("--listening-note", default="")
    ap.add_argument("--brief", type=Path, default=BRIEF)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if not args.summary.is_file():
        raise SystemExit(f"{args.summary} not found: run scripts/one_click.sh on the laptop first")
    s = json.loads(args.summary.read_text(encoding="utf-8"))
    if not s.get("target_laptop"):
        raise SystemExit("this summary is from a machine without an NVIDIA GPU: it cannot fill "
                         "the laptop rows (dev numbers stay labelled in the brief)")
    rows, status, verified = build_rows(s, args.listening, args.listening_note)
    text = args.brief.read_text(encoding="utf-8")
    for first_cell, row in rows.items():
        text = replace_row(text, first_cell, row)
    text = re.sub(r"^\*\*Status, .*?(?=\n\n)", status, text, count=1, flags=re.MULTILINE | re.DOTALL)
    if args.dry_run:
        print("\n".join([status, ""] + list(rows.values())))
    else:
        args.brief.write_text(text, encoding="utf-8")
        print(f"updated {args.brief.name}: {len(rows)} rows + status")
    if verified:
        print("Hindi meets every gate and the listening check: also run\n"
              "  python scripts/language_matrix.py --voice-verified Hindi")
    return 0


if __name__ == "__main__":
    sys.exit(main())
