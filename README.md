# Marico AI Retail Sales Assistant — prototype

Simulated outbound/inbound voice sales agent over a synthetic workbook. Plan: `IMPLEMENTATION_PLAN_V5.md`.

## Setup

Requires [uv](https://docs.astral.sh/uv/) (or any Python 3.11 environment).

```bash
uv venv --python 3.11 .venv
uv pip install -p .venv -e ".[dev]"
```

## Data

```bash
# Assert every workbook fact cited by the plan/brief (exit 1 on any mismatch)
.venv/bin/python scripts/profile_workbook.py --json results/workbook_profile.json

# Build (or reset) the SQLite database; all-or-nothing and reproducible
.venv/bin/python scripts/import_workbook.py --db data/marico.db
```

Re-running the import is the reset: it rebuilds simulated stock and all state from the workbook.

## Call plan

```bash
# Ranked AI queue, human queue, waiting and blocked retailers at a simulated time
.venv/bin/python scripts/call_plan.py --at 2026-11-20T17:00 --languages Hindi
```

## Tests

```bash
.venv/bin/python -m pytest
```

## Build status

| Step | Scope | Status |
|---|---|---|
| 1 | Repo, workbook profile assertions, validated SQLite import | Done |
| 2 | Catalogue/SKU resolution, mapped stock, pricing, session scoping | Done |
| 3 | Cart, versioned summary, playback-gated confirmation, order commit, distributor outbox | Done |
| 4 | Scheduling, eligibility, callbacks, complaint/escalation/insight/DNC outcomes | Done |
| 5 | Statistical recommendation policy | Next |
| 6 | Text conversation controller (LLM interface) | Planned |
| 7 | Voice adapters (RTX laptop) | Planned |
