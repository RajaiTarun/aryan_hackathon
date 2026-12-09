"""Voice benchmark: critical-field accuracy, stage latency and peak memory (plan V5 §5.1, §9.2).

Usage (on the demo laptop, LLM server running if configured):
  python scripts/voice_bench.py --audio-dir results/voice_fixtures/tester1   # real speech
  python scripts/voice_bench.py --synthetic                                  # TTS-made audio

Outputs results/voice_bench/<host>-<timestamp>.json and .md. Every number is measured in
this run; synthetic audio is labelled as such and is not evidence of real-speech accuracy.
Reports cold model loads separately from warm turns, with sample counts.
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.business.catalogue import Catalogue  # noqa: E402
from app.business.sessions import SessionManager  # noqa: E402
from app.clock import IST, SimClock  # noqa: E402
from app.config import build_interpreter, build_stt, build_tts, load_config  # noqa: E402
from app.conversation.actions import DialogueView  # noqa: E402
from app.conversation.controller import ConversationController  # noqa: E402
from app.storage.db import connect  # noqa: E402
from app.voice.audio import from_wav  # noqa: E402
from app.voice.evaluate import load_fixtures, score, tally  # noqa: E402
from app.voice.pipeline import LatencyLog, VoiceSession  # noqa: E402
from app.voice.stt import transcribe_robust  # noqa: E402


class MemorySampler(threading.Thread):
    """Peak process RSS, system RAM used and (if NVIDIA) total GPU memory used."""

    def __init__(self, interval: float = 0.25):
        super().__init__(daemon=True)
        self.interval = interval
        self.stop_event = threading.Event()
        self.peak = {"process_rss_gb": 0.0, "system_used_gb": 0.0, "vram_used_gb": None,
                     "swap_used_gb": 0.0}
        self.has_gpu = shutil.which("nvidia-smi") is not None

    def run(self) -> None:
        import psutil

        proc = psutil.Process()
        while not self.stop_event.is_set():
            vm, sw = psutil.virtual_memory(), psutil.swap_memory()
            self.peak["process_rss_gb"] = max(self.peak["process_rss_gb"], proc.memory_info().rss / 2**30)
            self.peak["system_used_gb"] = max(self.peak["system_used_gb"], (vm.total - vm.available) / 2**30)
            self.peak["swap_used_gb"] = max(self.peak["swap_used_gb"], sw.used / 2**30)
            if self.has_gpu:
                try:
                    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used",
                                          "--format=csv,noheader,nounits"],
                                         capture_output=True, text=True, timeout=2).stdout
                    used = sum(float(x) for x in out.split()) / 1024
                    self.peak["vram_used_gb"] = max(self.peak["vram_used_gb"] or 0.0, used)
                except Exception:
                    pass
            self.stop_event.wait(self.interval)

    def stop(self) -> dict:
        self.stop_event.set()
        self.join(timeout=2)
        return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in self.peak.items()}


def machine_info() -> dict:
    info = {"host": platform.node(), "platform": platform.platform(), "machine": platform.machine(),
            "python": platform.python_version()}
    try:
        import psutil
        info["ram_gb"] = round(psutil.virtual_memory().total / 2**30, 1)
        info["cpus"] = psutil.cpu_count(logical=True)
    except ImportError:
        pass
    if shutil.which("nvidia-smi"):
        info["gpu"] = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
                                      "--format=csv,noheader"], capture_output=True, text=True).stdout.strip()
    import importlib.metadata as md
    for pkg in ("faster-whisper", "ctranslate2", "kokoro", "torch"):
        try:
            info[pkg] = md.version(pkg)
        except md.PackageNotFoundError:
            info[pkg] = None
    return info


def memory_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", isolation_level=None)
    connect(path).backup(conn)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "demo.toml")
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "marico.db")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--audio-dir", type=Path)
    src.add_argument("--synthetic", action="store_true")
    ap.add_argument("--groups", default="fixtures,heldout,fresh")
    ap.add_argument("--call-repeats", type=int, default=2)
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "voice_bench")
    ap.add_argument("--label", default="")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    data = load_fixtures()
    sampler = MemorySampler()
    sampler.start()
    report: dict = {"when": datetime.now().isoformat(timespec="seconds"), "label": args.label,
                    "machine": machine_info(),
                    "audio_source": "recorded" if args.audio_dir else "synthetic_tts",
                    "audio_dir": str(args.audio_dir) if args.audio_dir else None,
                    "config": {"llm": cfg.llm.__dict__, "stt": cfg.stt.__dict__, "tts": cfg.tts.__dict__},
                    "cold": {}}

    # ------------------------------------------------------------------ cold loads
    t = time.perf_counter()
    stt, confidence = build_stt(cfg.stt)
    report["cold"]["stt_load_s"] = round(time.perf_counter() - t, 2)
    t = time.perf_counter()
    tts = build_tts(cfg.tts)
    report["cold"]["tts_load_s"] = round(time.perf_counter() - t, 2)
    interpreter = build_interpreter(cfg.llm)
    view = DialogueView(state="discovery", language="Hindi", last_agent_text="और कुछ?")
    if hasattr(interpreter, "fast_path"):
        t = time.perf_counter()
        interpreter.fast_path, fast = False, interpreter.fast_path
        interpreter.interpret("namaste", view)
        interpreter.fast_path = fast
        report["cold"]["llm_first_call_s"] = round(time.perf_counter() - t, 2)

    def audio_for(f: dict):
        if args.audio_dir:
            path = args.audio_dir / f"{f['id']}.wav"
            return from_wav(path.read_bytes()) if path.is_file() else None
        # Hindi TTS needs Devanagari input; Latin Hinglish produces garbled audio.
        return tts.synthesize(f.get("say_deva", f["say"]), f["language"]).audio

    # ------------------------------------------------------------------ critical fields
    products = Catalogue(memory_db(args.db)).all()
    field_rows, results_by_group = [], {}
    for group in args.groups.split(","):
        results = []
        for f in data.get(group, []):
            audio = audio_for(f)
            if audio is None:
                continue
            t0 = time.perf_counter()
            tr, problem = transcribe_robust(stt, audio, "Hindi", confidence,
                                            getattr(stt, "allowed_languages", ()))
            t1 = time.perf_counter()
            interp = None if problem else interpreter.interpret(tr.text, view)
            t2 = time.perf_counter()
            r = score(f, interp, products, stt_problem=problem)
            results.append(r)
            field_rows.append({"group": group, "id": f["id"], "say": f["say"], "heard": tr.text,
                               "stt_language": tr.language, "avg_logprob": round(tr.avg_logprob, 3),
                               "status": r.status, "detail": r.detail, "proposed": r.proposed,
                               "interpreter": interp.source if interp else "stt_gate",
                               "stt_s": round(t1 - t0, 3), "interpret_s": round(t2 - t1, 3),
                               "audio_s": round(tr.audio_s, 2)})
            print(f"{f['id']:4s} {r.status:8s} heard: {tr.text!r} {r.detail}")
        results_by_group[group] = tally(results)
    report["critical_fields"] = results_by_group
    report["field_rows"] = field_rows

    # ------------------------------------------------------------------ end-to-end call latency
    log = LatencyLog()
    call = data.get("call", [])
    call_audio = [audio_for(f) for f in call]
    if call and all(a is not None for a in call_audio):
        for _ in range(args.call_repeats):
            conn = memory_db(args.db)
            clock = SimClock(datetime(2026, 11, 20, 17, 0, tzinfo=IST))
            sessions = SessionManager(conn, clock)
            contact = conn.execute("SELECT contact_id FROM retailers WHERE retailer_id = ?",
                                   (data["retailer"],)).fetchone()[0]
            ctx = sessions.start_outbound(contact)
            controller = ConversationController(conn, clock, Catalogue(conn), sessions,
                                                ctx.session_id, interpreter)
            session = VoiceSession(controller, stt, tts, confidence=confidence, log=log)
            session.start()
            for audio in call_audio:
                if controller.closed:
                    break
                v = session.on_audio(audio)
                print(f"  call: heard {v.transcript.text!r} -> {v.turn.state.value}")
                if v.turn.summary:
                    session.on_playback_finished(v.turn.summary.utterance_id, v.turn.summary.generation)
            report.setdefault("call_outcomes", []).append(controller.outcome)
        report["latency_all_turns"] = log.summary()
        report["latency_warm"] = log.summary(skip_first=1)
        report["latency_rows"] = log.rows
    else:
        report["latency_all_turns"] = "call audio missing (record C1..C8 or use --synthetic)"

    report["memory_peak"] = sampler.stop()
    if hasattr(interpreter, "stats"):
        report["llm_stats"] = interpreter.stats

    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"{platform.node().split('.')[0]}-{datetime.now():%Y%m%d-%H%M%S}"
    (args.out / f"{stem}.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str),
                                            encoding="utf-8")
    (args.out / f"{stem}.md").write_text(render_md(report), encoding="utf-8")
    print(render_md(report))
    print(f"written {args.out / stem}.json/.md")
    return 0


def render_md(r: dict) -> str:
    m = r["machine"]
    lines = [f"# Voice benchmark — {m['host']} ({r['when']})", "",
             f"- Machine: {m['platform']}, RAM {m.get('ram_gb')} GB, GPU: {m.get('gpu', 'none')}",
             f"- Audio: **{r['audio_source']}**" + (" (TTS-generated; not real-speech evidence)"
                                                     if r["audio_source"] != "recorded" else ""),
             f"- STT {r['config']['stt']['model']} {r['config']['stt']['device']}/"
             f"{r['config']['stt']['compute_type']}; LLM {r['config']['llm']['provider']} "
             f"{r['config']['llm']['model']}; TTS {r['config']['tts']['provider']}",
             f"- Cold loads: {r['cold']}", "", "## Critical fields", "",
             "| Group | n | correct | clarify | wrong | correct rate | correct-or-clarify |",
             "|---|---|---|---|---|---|---|"]
    for g, t in r["critical_fields"].items():
        lines.append(f"| {g} | {t['n']} | {t['correct']} | {t['clarify']} | {t['wrong']} | "
                     f"{t['correct_rate']} | {t['correct_or_clarify_rate']} |")
    wrong = [x for x in r["field_rows"] if x["status"] != "correct"]
    if wrong:
        lines += ["", "| ID | status | said | heard | detail |", "|---|---|---|---|---|"]
        lines += [f"| {x['id']} | {x['status']} | {x['say']} | {x['heard']} | {x['detail']} |" for x in wrong]
    lat = r.get("latency_warm")
    if isinstance(lat, dict):
        lines += ["", f"## Warm turn latency (n={lat['turns']}, seconds)", "",
                  "| Stage | median | p95 | max |", "|---|---|---|---|"]
        for stage in LatencyLog.STAGES:
            if stage in lat:
                s = lat[stage]
                lines.append(f"| {stage} | {s['median']} | {s['p95']} | {s['max']} |")
        lines.append(f"\nCall outcomes: {r.get('call_outcomes')}")
    lines += ["", f"## Peak memory\n\n{r['memory_peak']}", ""]
    if r.get("llm_stats"):
        lines.append(f"LLM stats: {r['llm_stats']}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
