"""The laptop summary marks gates from measured numbers only; missing data is 'not measured'."""

from __future__ import annotations

from scripts.laptop_run import gates, render


def _voice(median, p95, turns=12, fields=None):
    return {"first_audio_s": {"median": median, "p95": p95, "max": p95, "n": turns},
            "warm_turns": turns, "critical_fields": fields, "memory_peak": {"swap_used_gb": 0.1},
            "machine": {"platform": "Windows-11", "gpu": "RTX 3060 Laptop GPU, 6144 MiB"}}


def test_nothing_measured_claims_nothing():
    assert {g["status"] for g in gates(None, None, None)} == {"not measured"}


def test_gates_follow_the_numbers():
    acc = {"summary": {"safety_audit_violations": 0,
                       "supplied_tuned": {"passed": 19, "n": 19, "failed": []}}}
    real = _voice(4.2, 7.5, fields={"fresh": {"n": 10, "correct": 7, "clarify": 2, "wrong": 1}})
    status = {g["gate"].split(":")[0]: g["status"] for g in gates(acc, None, real)}
    assert status["Safety"] == status["Functional text"] == "met"
    assert status["Voice, real speech"] == "met"                    # 9/10 = 90%
    assert status["Latency aim"] == "not met" and status["Latency viable"] == "met"


def test_too_few_turns_is_not_a_latency_result():
    g = {x["gate"].split(":")[0]: x["status"] for x in gates(None, _voice(1.0, 2.0, turns=5), None)}
    assert g["Latency aim"] == "not measured"


def test_summary_never_contains_a_host_name():
    s = {"when": "2026-12-09T10:00:00", "machine": {"platform": "Windows-11"}, "steps": [],
         "gates": gates(None, None, None), "acceptance": None, "voice_synthetic": None,
         "voice_real": None}
    text = render(s)
    assert "host" not in text.lower().replace("host and user names are not recorded", "")


def test_a_machine_without_nvidia_is_labelled_not_the_target_laptop():
    s = {"when": "2026-12-09T10:00:00", "machine": {"platform": "macOS"}, "steps": [],
         "target_laptop": False, "gates": gates(None, None, None), "acceptance": None,
         "voice_synthetic": None, "voice_real": None}
    assert "NOT the target laptop" in render(s)
