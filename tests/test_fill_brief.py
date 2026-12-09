"""The brief's laptop rows are filled only from a target-laptop summary, never by hand."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from scripts.fill_brief import BRIEF, main
from scripts.laptop_run import gates

ROOT = Path(__file__).resolve().parents[1]


def _summary(tmp_path, *, target=True, wrong=0, median=2.8, p95=5.5):
    fields = {"fresh": {"n": 12, "correct": 10, "clarify": 2 - wrong, "wrong": wrong},
              "fixtures": {"n": 18, "correct": 16, "clarify": 2, "wrong": 0}}
    real = {"first_audio_s": {"median": median, "p95": p95, "max": p95, "n": 15},
            "stt_s": {"median": 0.9}, "controller_s": {"median": 1.1}, "tts_first_s": {"median": 0.6},
            "warm_turns": 15, "critical_fields": fields, "call_outcomes": ["order_captured"],
            "memory_peak": {"process_rss_gb": 2.5, "system_used_gb": 9.1, "vram_used_gb": 4.2,
                            "swap_used_gb": 0.0}}
    acc = {"summary": {"safety_audit_violations": 0,
                       "supplied_tuned": {"passed": 19, "n": 19, "failed": []}}}
    s = {"when": "2026-12-10T09:30:00", "target_laptop": target,
         "machine": {"gpu": "NVIDIA GeForce RTX 3060 Laptop GPU, 6144 MiB"},
         "gates": gates(acc, None, real), "voice_real": real, "voice_synthetic": None}
    path = tmp_path / "summary.json"
    path.write_text(json.dumps(s), encoding="utf-8")
    brief = tmp_path / "brief.md"
    shutil.copy(BRIEF, brief)
    return path, brief


def test_mac_summary_is_refused(tmp_path):
    path, brief = _summary(tmp_path, target=False)
    with pytest.raises(SystemExit, match="NVIDIA"):
        main(["--summary", str(path), "--brief", str(brief)])


def test_rows_filled_from_the_summary_and_coverage_needs_listening(tmp_path):
    path, brief = _summary(tmp_path)
    main(["--summary", str(path), "--brief", str(brief)])
    text = brief.read_text(encoding="utf-8")
    assert "Laptop: pending" not in text and "Pending the laptop run" not in text
    assert "2.8 s / 5.5 s" in text and "VRAM 4.2 GB" in text and "26 correct" in text
    assert "**0/100**: not yet verified (listening check outstanding)" in text
    main(["--summary", str(path), "--brief", str(brief), "--listening", "ok"])
    assert "**30/100 (Hindi), verified on the target laptop**" in brief.read_text(encoding="utf-8")


def test_failed_gate_blocks_coverage_even_after_listening(tmp_path):
    path, brief = _summary(tmp_path, median=6.0, p95=9.0)          # latency not viable
    main(["--summary", str(path), "--brief", str(brief), "--listening", "ok"])
    text = brief.read_text(encoding="utf-8")
    assert "viable latency gate" in text and "30/100 (Hindi)" not in text
