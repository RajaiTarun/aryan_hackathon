"""One command for the target-laptop measurement run (plan V5 §9.2). Run it ON the laptop.

Usage:
  python scripts/laptop_run.py --config config/ollama.toml
  python scripts/laptop_run.py --config config/ollama.toml --audio-dir results/voice_fixtures/tester1

Steps (each runs even if an earlier one failed; every failure is reported):
  1. voice_check.py      environment, GPU, model loads, WAVs for the human listening check
  2. pytest              full test suite
  3. acceptance.py       CS01-CS19 + safety, text, with the chosen config (label "<model>.laptop")
  4. voice_bench.py      synthetic smoke (Kokoro audio: latency/memory only, not accuracy)
  5. voice_bench.py      real recorded speech, if --audio-dir is given (record it first with
                         scripts/record_fixtures.py --speaker NAME)
Then writes results/laptop/summary.md (+ .json): hardware without host or user names, the
measured numbers and the plan's gates, each marked met / not met / not measured. Nothing is
filled in by hand; anything not measured in this run says so.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
# Child processes print Devanagari into pipes: force UTF-8 (Windows defaults to a code page).
CHILD_ENV = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
SAFE_MACHINE_KEYS = ("platform", "machine", "python", "ram_gb", "cpus", "gpu", "faster-whisper",
                     "ctranslate2", "kokoro", "torch", "torch_cuda")


def run(name: str, cmd: list[str], log: list[dict], timeout: int = 3600) -> str:
    print(f"\n=== {name}: {' '.join(Path(c).name if c == PY else c for c in cmd)}", flush=True)
    started = time.perf_counter()
    try:
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace", env=CHILD_ENV)
        out, code = proc.stdout + proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as exc:
        out, code = f"timeout after {timeout}s\n{exc.stdout or ''}", -1
    print(out[-3000:], flush=True)
    log.append({"step": name, "exit_code": code, "seconds": round(time.perf_counter() - started, 1)})
    return out


def written_json(output: str) -> Path | None:
    m = re.findall(r"written (.+?)\.json", output)
    return Path(m[-1] + ".json") if m else None


def gate(ok: bool | None, text: str) -> dict:
    return {"status": "not measured" if ok is None else ("met" if ok else "not met"), "gate": text}


def voice_summary(path: Path | None) -> dict | None:
    if not path or not path.is_file():
        return None
    r = json.loads(path.read_text(encoding="utf-8"))
    warm = r.get("latency_warm") if isinstance(r.get("latency_warm"), dict) else {}
    return {"audio_source": r.get("audio_source"),
            "machine": {k: v for k, v in (r.get("machine") or {}).items() if k in SAFE_MACHINE_KEYS},
            "cold": r.get("cold"), "critical_fields": r.get("critical_fields"),
            "first_audio_s": warm.get("first_audio_s"), "stt_s": warm.get("stt_s"),
            "controller_s": warm.get("controller_s"), "tts_first_s": warm.get("tts_first_s"),
            "warm_turns": warm.get("turns"), "memory_peak": r.get("memory_peak"),
            "llm_stats": r.get("llm_stats"), "call_outcomes": r.get("call_outcomes")}


def gates(acc: dict | None, synth: dict | None, real: dict | None) -> list[dict]:
    out = []
    s = (acc or {}).get("summary", {})
    out.append(gate(None if not s else s.get("safety_audit_violations") == 0,
                    "Safety: 0 audit violations (unconfirmed/duplicate/over-stock orders, disclosures)"))
    tuned = s.get("supplied_tuned")
    out.append(gate(None if not tuned else tuned["passed"] == tuned["n"],
                    "Functional text: 19/19 supplied cases (tuned phrasing)"))
    fields = (real or {}).get("critical_fields") or {}
    n = sum(g.get("n", 0) for g in fields.values())
    good = sum(g.get("correct", 0) + g.get("clarify", 0) for g in fields.values())
    out.append(gate(None if not n else good / n >= 0.9,
                    f"Voice, real speech: >=90% critical fields correct or clarified "
                    f"({good}/{n})" if n else "Voice, real speech: >=90% correct or clarified"))
    lat = (real or synth or {}).get("first_audio_s") or {}
    turns = (real or synth or {}).get("warm_turns") or 0
    have = bool(lat) and turns >= 10
    src = "real" if real and real.get("first_audio_s") else "synthetic"
    out.append(gate(None if not have else lat["median"] <= 3 and lat["p95"] <= 6,
                    f"Latency aim: first audio median <=3 s / p95 <=6 s on >=10 warm turns ({src})"))
    out.append(gate(None if not have else lat["median"] <= 5 and lat["p95"] <= 8,
                    f"Latency viable: median <=5 s / p95 <=8 s ({src})"))
    mem = (real or synth or {}).get("memory_peak") or {}
    out.append(gate(None if not mem else (mem.get("swap_used_gb") or 0) < 1.0,
                    "Memory: no sustained swap (peak swap < 1 GB during the run); no OOM"))
    return out


def render(s: dict) -> str:
    if s.get("target_laptop", True):
        head = [f"# Target-laptop run — {s['when']}", "",
                "Generated by `scripts/laptop_run.py` on a machine with an NVIDIA GPU."]
    else:
        head = [f"# Development-machine run (NOT the target laptop) — {s['when']}", "",
                "**No NVIDIA GPU found: these numbers are not RTX 3060 laptop results and must "
                "not be reported as such.**"]
    out = head + ["Host and user names are not recorded. Synthetic-audio rows measure "
                  "latency/memory only, not speech accuracy.", "", "## Machine", ""]
    out += [f"- {k}: {v}" for k, v in (s.get("machine") or {"unknown": "no voice bench ran"}).items()]
    out += ["", "## Gates (plan V5 §9.2)", "", "| Gate | Status |", "|---|---|"]
    out += [f"| {g['gate']} | **{g['status']}** |" for g in s["gates"]]
    out += ["", "## Steps", "", "| Step | Exit | Seconds |", "|---|---|---|"]
    out += [f"| {x['step']} | {x['exit_code']} | {x['seconds']} |" for x in s["steps"]]
    for key, title in (("voice_real", "Voice bench — real recorded speech"),
                       ("voice_synthetic", "Voice bench — synthetic smoke (latency/memory only)")):
        v = s.get(key)
        out += ["", f"## {title}", ""]
        if not v:
            out.append("Not run.")
            continue
        for name, g in (v.get("critical_fields") or {}).items():
            out.append(f"- {name}: n {g['n']}, correct {g['correct']}, clarify {g['clarify']}, "
                       f"wrong {g['wrong']}")
        for stage in ("stt_s", "controller_s", "tts_first_s", "first_audio_s"):
            x = v.get(stage)
            if x:
                out.append(f"- warm {stage}: median {x['median']} / p95 {x['p95']} / max {x['max']} "
                           f"(n {x['n']})")
        out.append(f"- cold loads: {v.get('cold')}")
        out.append(f"- memory peak: {v.get('memory_peak')}")
        out.append(f"- LLM stats: {v.get('llm_stats')}")
    a = s.get("acceptance")
    out += ["", "## Acceptance (text)", ""]
    if a:
        for k, val in a["summary"].items():
            if isinstance(val, dict) and "n" in val:
                out.append(f"- {k}: {val['passed']}/{val['n']} {('failed ' + ', '.join(val['failed'])) if val['failed'] else ''}")
        out.append(f"- audit violations: {a['summary']['safety_audit_violations']}")
    else:
        out.append("Not run or failed.")
    out += ["", "Still needed from a person: listen to `results/voice_check/` WAVs "
            "(LISTEN_CHECKLIST.md) and decide whether Hindi voice is verified; then run "
            "`python scripts/language_matrix.py --voice-verified Hindi`.", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "ollama.toml")
    ap.add_argument("--audio-dir", type=Path)
    ap.add_argument("--skip", default="", help="comma list: check,tests,acceptance,synthetic")
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "laptop")
    args = ap.parse_args(argv)
    skip = set(filter(None, args.skip.split(",")))
    cfg = str(args.config)
    steps: list[dict] = []
    if "check" not in skip:
        run("voice_check", [PY, "scripts/voice_check.py", "--config", cfg], steps)
    if "tests" not in skip:
        run("pytest", [PY, "-m", "pytest", "-q"], steps)
    acc = None
    if "acceptance" not in skip:
        label = "laptop" if shutil.which("nvidia-smi") else "dev_machine"
        out = run("acceptance", [PY, "scripts/acceptance.py", "--config", cfg, "--label",
                                 label, "--out", str(args.out / "acceptance")], steps)
        path = written_json(out)
        acc = json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else None
    synth = real = None
    if "synthetic" not in skip:
        out = run("voice_bench synthetic", [PY, "scripts/voice_bench.py", "--config", cfg,
                                            "--synthetic", "--label", "laptop-synthetic"], steps)
        synth = voice_summary(written_json(out))
    if args.audio_dir:
        out = run("voice_bench real speech", [PY, "scripts/voice_bench.py", "--config", cfg,
                                              "--audio-dir", str(args.audio_dir), "--label",
                                              "laptop-real"], steps)
        real = voice_summary(written_json(out))
    summary = {"when": datetime.now().isoformat(timespec="seconds"), "config": args.config.name,
               "target_laptop": shutil.which("nvidia-smi") is not None,
               "machine": (real or synth or {}).get("machine"), "steps": steps,
               "gates": gates(acc, synth, real), "acceptance": acc and {"summary": acc["summary"]},
               "voice_synthetic": synth, "voice_real": real}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                           encoding="utf-8")
    (args.out / "summary.md").write_text(render(summary), encoding="utf-8")
    print("\n" + render(summary))
    print(f"written {args.out / 'summary'}.json/.md")
    return 0 if all(x["exit_code"] == 0 for x in steps) else 1


if __name__ == "__main__":
    raise SystemExit(main())
