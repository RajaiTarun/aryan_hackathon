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

## Recommendations

```bash
# Primary/cross-sell picks, suppressions and explanation fidelity (read-only, in-memory copy)
.venv/bin/python scripts/recommendations.py R063 R084 R062 --mode standard
```

## Text call simulator

```bash
# Outbound call through scheduler eligibility (in-memory copy of the DB; add --persist to write)
.venv/bin/python scripts/chat.py --retailer R063
# Retailer-initiated call (no sales pitch); scripted input, one utterance per line
.venv/bin/python scripts/chat.py --retailer R063 --inbound
.venv/bin/python scripts/chat.py --retailer R063 --script my_call.txt
```

The interpreter is chosen in `config/demo.toml`: `provider = "rules"` (deterministic, offline)
or `"openai_compatible"` for a local `llama-server`/Ollama endpoint (e.g. Qwen3-4B Q4 GGUF).
The model only proposes typed actions; code resolves products, checks stock and price, writes
every reply from templates and commits only after a fully played summary plus an explicit,
unconditional "yes" (checked deterministically, whatever the model said).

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
| 5 | Recommendation policy (own history, stock caps, cross-sell/trade-up, cohort fallback), explanation fidelity | Done |
| 6 | Text conversation controller: rules + LLM interpreters, grounded templates, CS01–CS19 text tests | Done |
| 7 | Voice adapters (RTX laptop): STT, local LLM server, TTS, latency/VRAM measurement | Next |
