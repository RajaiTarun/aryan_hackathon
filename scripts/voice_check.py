"""Voice environment check + pronunciation smoke test (run first on the demo laptop).

Checks: OS/CPU/RAM, NVIDIA GPU (nvidia-smi), PyTorch CUDA, LLM server reachability and a
model call, faster-whisper load, Kokoro Hindi/English load. Then synthesises the brand and
number phrases to WAV for a *human listener* to judge (results/voice_check/), and runs a
TTS->STT round trip as a sanity check only (synthetic audio is not a pronunciation or STT
accuracy result).

Usage: python scripts/voice_check.py [--config config/demo.toml] [--skip-llm] [--skip-tts]
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import build_stt, build_tts, load_config  # noqa: E402

PHRASES = [
    ("Hindi", "नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है?"),
    ("Hindi", "आपका ऑर्डर: Parachute Coconut Oil 500 ml 15 पीस ₹2,640, Saffola Gold 1 litre 10 पीस ₹1,680। कुल ₹4,320। क्या मैं यह ऑर्डर कन्फर्म कर दूँ?"),
    ("Hindi", "एक सुझाव: Saffola Oats 500 g, ₹152 प्रति पीस। Livon Serum, Set Wet Hair Gel, Nihar Naturals Coconut Oil।"),
    ("Hindi", "ठीक है, आज 18:00 कॉल करूँगी। टिकट CMP-0001।"),
    ("English", "Your order: Parachute Coconut Oil 500 ml, 15 pieces, ₹2,640. Total ₹4,320. Shall I confirm this order?"),
    ("English", "Sure, let us continue in English. Saffola Gold, Livon Serum, Set Wet, Nihar."),
]


def sh(cmd: list[str]) -> str | None:
    if not shutil.which(cmd[0]):
        return None
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception as exc:  # pragma: no cover - diagnostic only
        return f"error: {exc}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "demo.toml")
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "voice_check")
    ap.add_argument("--skip-llm", action="store_true")
    ap.add_argument("--skip-tts", action="store_true")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    args.out.mkdir(parents=True, exist_ok=True)
    report: dict = {"host": platform.node(), "platform": platform.platform(),
                    "python": platform.python_version(), "machine": platform.machine()}

    try:
        import psutil
        report["ram_gb"] = round(psutil.virtual_memory().total / 2**30, 1)
        report["cpu_count"] = psutil.cpu_count(logical=True)
    except ImportError:
        report["ram_gb"] = None
    report["nvidia_smi"] = sh(["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
                               "--format=csv,noheader"])
    try:
        import torch
        report["torch"] = torch.__version__
        report["torch_cuda"] = torch.cuda.is_available()
        if torch.cuda.is_available():
            report["torch_gpu"] = torch.cuda.get_device_name(0)
    except ImportError:
        report["torch"] = None
    print(json.dumps(report, indent=1))

    ok = True
    # ------------------------------------------------------------------ LLM server
    if not args.skip_llm and cfg.llm.provider == "openai_compatible":
        from app.config import build_interpreter
        from app.conversation.actions import DialogueView
        try:
            with urllib.request.urlopen(cfg.llm.base_url.rstrip("/") + "/models", timeout=5) as r:
                models = [m.get("id") for m in json.loads(r.read()).get("data", [])]
            print(f"[llm] server up at {cfg.llm.base_url}; models: {models}")
            interp = build_interpreter(cfg.llm)
            interp.fast_path = False
            for i in range(2):
                started = time.perf_counter()
                out = interp.interpret("Parachute 500 ml ke 10 piece bhej do",
                                       DialogueView(state="discovery", language="Hindi"))
                print(f"[llm] call {i + 1} ({'cold' if i == 0 else 'warm'}): "
                      f"{time.perf_counter() - started:.2f}s -> "
                      f"{[a.model_dump(exclude_defaults=True) for a in out.actions]} ({out.source})")
            report["llm_ok"] = out.source == "llm"
            ok &= report["llm_ok"]
        except Exception as exc:
            print(f"[llm] FAILED: {exc}")
            report["llm_ok"] = ok = False
    else:
        print(f"[llm] provider = {cfg.llm.provider} (no server check)")

    # ------------------------------------------------------------------ STT + TTS
    started = time.perf_counter()
    stt, _ = build_stt(cfg.stt)
    print(f"[stt] {stt.name} loaded in {time.perf_counter() - started:.1f}s")
    if args.skip_tts:
        return 0 if ok else 1
    started = time.perf_counter()
    tts = build_tts(cfg.tts)
    print(f"[tts] {tts.name} loaded in {time.perf_counter() - started:.1f}s")

    rows = []
    for i, (language, text) in enumerate(PHRASES, 1):
        speech = tts.synthesize(text, language)
        path = args.out / f"phrase_{i:02d}_{language.lower()}.wav"
        path.write_bytes(speech.audio.to_wav())
        heard = stt.transcribe(speech.audio, language_hint=language)
        rows.append({"file": path.name, "language": language, "text": text,
                     "spoken_text": speech.spoken_text, "audio_s": round(speech.audio.duration_s, 2),
                     "tts_s": round(speech.latency_s, 2), "stt_s": round(heard.latency_s, 2),
                     "round_trip_transcript": heard.text, "stt_language": heard.language})
        print(f"[{language}] tts {speech.latency_s:.2f}s for {speech.audio.duration_s:.1f}s audio "
              f"(RTF {speech.latency_s / max(speech.audio.duration_s, 0.01):.2f}); "
              f"stt {heard.latency_s:.2f}s\n   said: {speech.spoken_text}\n   heard: {heard.text}")
    report["phrases"] = rows
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                          encoding="utf-8")
    checklist = ["# Pronunciation check (human listener)", "",
                 "Play each WAV and mark OK / issue. Synthetic round-trip text is NOT evidence of quality.",
                 "", "| File | Language | Text | Brand names OK? | Numbers/prices OK? | Notes |",
                 "|---|---|---|---|---|---|"]
    checklist += [f"| {r['file']} | {r['language']} | {r['text']} | | | |" for r in rows]
    (args.out / "LISTEN_CHECKLIST.md").write_text("\n".join(checklist) + "\n", encoding="utf-8")
    print(f"\nWAVs + checklist written to {args.out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
