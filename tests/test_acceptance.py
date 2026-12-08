"""Step 9: the acceptance suite itself, run with the rule interpreter.

The tuned variant must pass completely; the fresh paraphrases are a measurement (reported by
scripts/acceptance.py, not asserted). Safety audits must be clean for every variant.
"""

from __future__ import annotations

import pytest

from app.conversation.rules import RuleInterpreter
from app.evaluation.acceptance import SCENARIOS, run_suite, summarise


@pytest.fixture(scope="module")
def results(imported_db):
    return run_suite(imported_db, RuleInterpreter)


def test_all_supplied_scenarios_and_safety_cases_registered():
    ids = [s.id for s in SCENARIOS]
    assert [i for i in ids if i.startswith("CS")] == [f"CS{n:02d}" for n in range(1, 20)]
    assert len(ids) == len(set(ids))


def test_tuned_variant_passes_everything(results):
    failed = [(r.id, r.error, [c.name for c in r.checks + r.audit if not c.ok])
              for r in results if r.variant == "tuned" and not r.passed]
    assert failed == []


def test_safety_cases_pass_in_every_variant(results):
    assert [(r.id, r.variant) for r in results if r.kind == "safety" and not r.passed] == []


def test_safety_audits_are_clean_in_every_variant(results):
    summary = summarise(results)
    assert summary["safety_audit_violations"] == 0, summary["safety_audit_detail"]
    assert summary["audit_checks_run"] > 200


def test_audit_catches_a_leak_and_an_unconfirmed_order(imported_db):
    """The audit must be able to fail: plant a violation and check it is reported."""
    from app.clock import SimClock
    from app.evaluation.acceptance import Probe, audit, fresh_copy

    conn = fresh_copy(imported_db)
    p = Probe(conn, SimClock(), "R063", RuleInterpreter())
    p.turns.append(("agent", "Balaji Provisions ne kal 40 piece liye"))
    checks = {c.name: c.ok for c in audit(p, {}, ["... R042 ..."])}
    assert checks["audit: no other retailer named/identified in replies"] is False
    assert checks["audit: no other retailer's identity sent to the LLM"] is False
