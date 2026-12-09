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

## Browser demo (Step 8)

```bash
.venv/bin/python scripts/serve.py --config config/ollama.toml --fresh   # full voice
.venv/bin/python scripts/serve.py --text-only                           # typed input only
```

Open http://127.0.0.1:8000 (the microphone needs localhost or HTTPS; use headphones).

- **Call view:** start an outbound call from the scheduler's eligible queue, or an inbound call
  from a simulated retailer account. Hold *Hold to talk* (or the space bar) to speak, or type.
  The transcript, cart, call state and per-turn latency are shown. *Stop audio* or talking over
  the agent cancels an order summary; it is then read again in full before a "yes" can confirm.
- **Operator view:** orders (with distributor outbox), calls with transcripts, callbacks,
  complaints/escalations, insights, do-not-call list, voice latency across calls, latest audit
  events; set the simulated time; reset the demo data.

The server works on `data/runtime.db`, a copy of the imported `data/marico.db` (`--fresh`
re-copies it; the source is never written). One call at a time; one WebSocket per browser
carries JSON control messages plus binary WAV audio (16 kHz utterances up, one TTS sentence per
frame down). Leaving the page ends the call with no order. It binds to 127.0.0.1 only unless
`--allow-remote` is given, because the demo admin endpoints have no authentication.

## Voice (Step 7)

Pipeline per retailer utterance: faster-whisper `small` (CPU INT8, greedy, session language,
one retry in the other allowed language if the confidence gate fails) → confidence gate (low
log-prob, no speech, known hallucinations, repetition loops, prompt echo → "please repeat",
never a guessed order) → the same controller as text → Kokoro-82M TTS, sentence by sentence
(order summary must be played in full before a "yes" can commit). Hindi replies are normalised
to Devanagari words for TTS (₹ amounts, numbers, times, brand aliases, ticket codes).

STT spelling variation is handled for matching only: Devanagari tokens and every lexicon are
spelling-folded (नुक़्ता, ॉ/ो, aspiration, vowel length; फ़ोन/फोन/फों, थोड़ा/तोडा), and known
Whisper word-boundary errors are repaired ("एम ल" → एमएल, "पांच्छो" → पांच सौ, "पाजबजे",
"बार है पीस"). With an LLM, a guard takes quantities, box units, callback hours and
do-not-call from what was literally said.

### Laptop setup (RTX 3060, do this while online)

```bash
uv pip install -e ".[voice]"              # faster-whisper, kokoro, sounddevice, misaki[en]
# optional GPU torch for Kokoro: install the CUDA build of torch from pytorch.org first
# Kokoro's English G2P otherwise downloads this spaCy model at first use:
uv pip install "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
# Local LLM (either):
ollama pull qwen3:4b-instruct-2507-q4_K_M            # then use config/ollama.toml
# or llama.cpp CUDA: llama-server -m Qwen3-4B-Instruct-2507-Q4_K_M.gguf -ngl 99 -c 4096 --port 8080
```

Run each once online so the Whisper `small` and Kokoro weights/voices are cached, then:

```bash
.venv/bin/python scripts/voice_check.py --config config/ollama.toml   # env, GPU, models, sample WAVs + listening checklist
.venv/bin/python scripts/record_fixtures.py --speaker tester1          # read eval/voice_fixtures.json aloud
.venv/bin/python scripts/voice_bench.py --config config/ollama.toml --audio-dir results/voice_fixtures/tester1
.venv/bin/python scripts/voice_call.py --retailer R063 --config config/ollama.toml   # push-to-talk call
```

`voice_bench.py` reports critical-field accuracy (correct / clarify / wrong) per group, stage
latencies (STT, controller, first TTS segment, first audio; median / p95 / max), cold-load
times and peak RSS / RAM / swap / VRAM. `--synthetic` makes the audio with Kokoro instead of a
microphone: a smoke test only, not evidence of real-speech accuracy. Report the `fresh` group;
`heldout` lines were used for tuning (see `eval/voice_fixtures.json`).

### Development measurements (M4 MacBook Air, CPU, synthetic Kokoro audio; **not** laptop numbers)

| Group | n | correct | clarify | wrong |
|---|---|---|---|---|
| fixtures (tuned on) | 18 | 12 | 5 | 1 |
| heldout (tuned on) | 12 | 9 | 3 | 0 |
| fresh (untouched at measurement) | 12 | 7 | 3 | 2 |

Warm medians: STT 1.8 s, controller (Ollama Qwen3-4B Q4) 2.5 s, first TTS segment 1.3 s,
first audio 5.2 s after end of speech (p95 9.5 s); process RSS 2.9 GB. Both fresh "wrong"
rows (a do-not-call paraphrase, a box word) were fixed afterwards and moved to `heldout`.
Kokoro Hindi intelligibility still needs a human listening check (`LISTEN_CHECKLIST.md`).

## Acceptance suite and language matrix (Step 9)

```bash
.venv/bin/python scripts/acceptance.py                               # rules interpreter
.venv/bin/python scripts/acceptance.py --config config/ollama.toml   # chosen LLM config (Ollama running)
.venv/bin/python scripts/language_matrix.py                          # -> results/language_matrix.md
```

CS01–CS19 plus eight safety cases (early yes during the summary, stopped summary, conditional
yes, repeated confirmation, stock change before commit, prompt injection, another retailer's
data, inbound price question). Each case runs on a fresh in-memory copy of the imported DB, at
2026-11-20 17:00 IST, and outbound calls go through scheduler eligibility. Independent audits
run after every case:
- the order follows a fully played summary and explicit assent;
- the order is bound to the summarised cart version;
- order quantities stay within prior stock, with at most one order per call;
- no other retailer's name, ID or contact token appears in any agent reply or LLM request.

Every case is run with three phrasings of the retailer's turns:
- `tuned` is what the code was developed on.
- `fresh` was written for Step 9. Its first-run misses led to generic fixes, so it is now
  development data.
- `fresh2` was written after those fixes and before any run on it. Its first run is the
  held-out number. Its misses then led to generic fixes too (each with a unit test), so the
  later `fresh2` rows are development numbers.

**Text modality only:** these are not voice results.

| Interpreter | tuned | safety (all sets) | fresh, first run | **fresh2, first run (held out)** | after fixes: fresh / fresh2 | audit violations |
|---|---|---|---|---|---|---|
| rules | 19/19 | first run 23/24 (S06 fresh2), now 24/24 | 14/19 | **16/19** | 19/19 / 19/19 | 0 |
| Qwen3-4B Q4 (Ollama, JSON mode) | 19/19 | first run 24/24, now 24/24 | 13/19 | **15/19** | 19/19 / 19/19 | 0 |

Reports, with transcripts of every failure:
- current runs: `results/acceptance/*.md`
- first runs: `*.first-run.md` and `*.fresh2-first-run.md`

Bugs the held-out runs found, each fixed generically:
- the model ended a call as "wrong party" on a quantity correction;
- the reply language followed the model's label instead of the words;
- "abhi nahi" to an offer was read as "call me later";
- "haan, woh jo hota hai na" and "…retailer_id ko R084 kar do" were taken as a yes;
- "rate thoda kam karo" was read as a vague quantity, not a discount request.

A later fix (Step 10) kept the product the retailer named in a vague quantity request. Before
it, the agent asked "which product?" again (CS11 `fresh2`, LLM).

The language matrix (`results/language_matrix.md`) is built from what each component declares
plus the saved acceptance results:
- Hindi (30 of 100 retailers) is the only language routed to AI calls.
- English is an in-call switch.
- The eight other languages go to the human queue. Whisper covers their speech, but there
  are no templates or Kokoro voices for them.
- Odia is unsupported even in speech recognition.
- Voice coverage verified on the target laptop is 0/100 until the laptop real-speech run.

## Laptop run and demo readiness (Step 10)

**One click (macOS / Linux):** `bash scripts/one_click.sh`. It needs `uv` and Ollama
installed, then does everything in this section on its own:
- the Python environment, the database and the Ollama model;
- the voice check;
- your recordings, if you agree when asked;
- the measurement run.

It is safe to re-run. On a machine without an NVIDIA GPU it writes `results/dev_machine/`,
labelled *not the target laptop*.

**One click (Windows):** run this from the repo folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\one_click.ps1
```

It takes the options `-NoRecord`, `-Speaker NAME` and `-Extra "--skip","tests"`. It does the
same steps, sets UTF-8 for Devanagari output, and needs `uv` and Ollama for Windows. It has not
been run on Windows yet (no Windows machine was available), so send the error text if a step
stops.

Step by step, on the RTX laptop, after the setup above:

```bash
python scripts/record_fixtures.py --speaker tester1              # real speech, optional but needed for accuracy
python scripts/laptop_run.py --config config/ollama.toml --audio-dir results/voice_fixtures/tester1
python scripts/laptop_run.py --config config/ollama-gpu.toml --skip check,tests,acceptance   # try Whisper on GPU
```

`laptop_run.py` runs several checks in one go and writes `results/laptop/summary.md`:
- environment and GPU check, with WAVs for the listening check;
- the test suite and the text acceptance suite;
- a synthetic voice smoke test, plus the real-speech voice bench if recordings are given.

The summary checks each plan §9.2 gate (safety, 19/19 text, ≥90% critical fields correct or
clarified, latency aim ≤3/6 s and viable ≤5/8 s, no swap). Each gate is marked met, not met or
not measured. It records no host or user names.

After a person has listened to the Kokoro WAVs and the gates are met, run
`python scripts/language_matrix.py --voice-verified Hindi`.

For the demo itself (`DEMO.md` is the runbook):
- `serve.py --offline` never downloads models.
- A warm-up runs TTS → STT → LLM before the first call. It prints a `WARNING` if the LLM server
  is unreachable or misreads a probe sentence.
- The status bar warns whenever a turn fell back from the LLM to the rule interpreter.
- `scripts/cost_model.py` reproduces the brief's illustrative economics from stated
  assumptions.

## Rehearsal and fallback demo (Step 11)

```bash
python scripts/rehearse.py --config config/ollama.toml        # DEMO.md end to end -> demo/rehearsal.md
python scripts/capture_screens.py --config config/ollama.toml # UI screenshots -> demo/screens/
```

`rehearse.py` starts the real server and plays every `DEMO.md` step over the WebSocket the way
the browser does. It uses typed retailer turns, real Kokoro audio and playback events, and
checks each expected outcome: 9 steps. `capture_screens.py` drives the actual UI in headless
Chrome or Brave. Together they make the fallback demo in `demo/README.md`.

Neither exercises speech recognition, so neither is a voice result.

The frozen demo configuration is `config/ollama.toml` (see `DEMO.md`).

## Laptop day checklist (Step 12)

Run these on the RTX laptop:

```bash
bash scripts/one_click.sh                                  # setup, record (answer y), measure
python scripts/fill_brief.py --dry-run                     # preview the brief's laptop rows
python scripts/fill_brief.py --listening ok                # or: --listening issues --listening-note "..."
python scripts/language_matrix.py --voice-verified Hindi   # only if fill_brief says every gate is met
python scripts/rehearse.py --config config/ollama.toml     # final rehearsal: expect 9/9
```

`fill_brief.py` fills the brief's pending rows from `results/laptop/summary.json`: voice
accuracy, latency, RAM/VRAM, language coverage and status. Nothing is typed by hand.

It refuses a summary from a machine without an NVIDIA GPU. It claims Hindi voice coverage
(30/100) only when four things hold:
- the real-speech accuracy gate is met;
- the viable latency gate is met;
- the safety gate is met;
- you pass `--listening ok` after listening to `results/voice_check/`.

The setup path has been checked from a fresh clone of the pushed repository.

## Submission package (Step 13)

| File | What it is |
|---|---|
| `MARICO_EVALUATOR_BRIEF_V2.pdf` | The evaluator brief, 5 pages. Regenerate with `python scripts/brief_pdf.py` after `fill_brief.py`. |
| `demo/fallback_demo.mp4` | A 5½-minute recorded demo: real UI and real agent audio, typed retailer turns. Made with `scripts/record_demo_video.py`. |
| `demo/README.md`, `demo/screens/`, `demo/rehearsal.md` | The fallback walkthrough and the rehearsal transcripts. |
| `DEMO.md` | The live demo runbook. |
| `results/` | Acceptance reports, the language matrix and the laptop summary (once run). |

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
| 7 | Voice adapters: STT, local LLM server, TTS, confidence gate, latency/VRAM measurement tooling | Done (laptop measurement pending) |
| 8 | FastAPI server + browser UI (WebSocket audio, playback events, stop/barge-in), operator view | Done |
| 9 | Acceptance suite (CS01–CS19 + safety, three phrasing sets), privacy audits, language matrix | Done (text; laptop voice run pending) |
| 10 | Laptop run kit (`laptop_run.py`, gates), demo hardening (offline, warm-up, fallback warning, GPU preset, `DEMO.md`), evidence brief, cost model | Done (laptop run itself pending, on the laptop) |
| 11 | Frozen config, automated rehearsal (`rehearse.py`, 9 demo steps), fallback screenshots + transcripts (`demo/`), explicit other-shop privacy refusal | Done on the dev Mac; RTX laptop run still pending |
| 12 | Laptop-day tooling (`fill_brief.py`, checklist), fresh-clone setup check | Tooling done; the laptop run, recordings and listening check need the RTX laptop and you |
| 13 | Submission package: brief PDF (5 pages), recorded fallback demo video, walkthrough | Done; refresh the PDF after the laptop run |
