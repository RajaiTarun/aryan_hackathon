# Marico AI Retail Relationship Assistant
## Product, technology and evidence brief

**Status, 9 December 2026:** the prototype is built, its text behaviour is measured and the
demo is rehearsed end to end on a development Mac (Section 6). Voice latency, memory and real-speech accuracy on the target RTX 3060 laptop are **pending**
the laptop run (`scripts/laptop_run.py` → `results/laptop/summary.md`). Development numbers from
an M4 Mac are labelled as such and are not laptop results. Internal detail is in
`IMPLEMENTATION_PLAN_V5.md`; the demo procedure is in `DEMO.md`.

### 1. Business problem and product

General Trade sales calls are limited by:
- human calling capacity;
- retailer availability;
- language differences;
- inconsistent personalisation.

The prototype is an AI sales representative that holds a two-way Hindi–English voice
conversation in a simulated phone call in the browser. Each call:
1. uses the retailer's own purchase summaries and the stock at the retailer's mapped
   distributor to recommend products;
2. clarifies what the retailer actually wants;
3. builds a draft order and reads all of it back;
4. records a structured order only after the read-back has finished and the retailer has said
   a plain yes.

Refusals, complaints, callbacks and "do not call" are legitimate outcomes, recorded as such.

The differentiator is reliable, grounded order capture with explainable business decisions,
not a generic voice chatbot:
- Prices, stock, quantities and commits come from code, never from the language model.
- Replenishment suggestions come from purchase summaries, not from a learned demand forecast.
- Retailers can also call in, to ask prices or stock or to place an order. These inbound
  calls get no sales pitch.
- No model was trained.

### 2. Architecture and deployment

```text
Scheduler (eligibility, ranking) / inbound account
              ↓
Browser push-to-talk → STT → LLM interpretation (typed action proposals only)
              ↓
Session controller → scoped business tools ↔ SQLite + CPU recommendation policy
              ↓
Template replies (Hindi/English) → TTS → browser playback events (finished / stopped)
```

Selected configuration (one frozen config for the demo):

| Stage | Choice | Notes |
|---|---|---|
| STT | faster-whisper small, CPU INT8 | Confidence gate: silence, low confidence, hallucination, repetition, prompt echo → "please repeat". A GPU variant (`config/ollama-gpu.toml`) is to be measured on the laptop. |
| LLM | Qwen3-4B-Instruct-2507 Q4_K_M via Ollama | Any OpenAI-compatible local server works (llama.cpp server also works). |
| TTS | Kokoro-82M | Hindi `hf_alpha`, English `af_heart`. |
| App | FastAPI + one WebSocket per browser; SQLite | One active call at a time; binds to localhost only. |

**Language model.** The model only turns the retailer's words into typed action proposals,
validated by Pydantic. A deterministic guard then takes safety-critical values from what was
literally said:
- quantities and "add" versus "set";
- boxes versus pieces;
- callback times;
- do-not-call;
- the reply language.

It rejects an LLM "yes", a wrong-party ending or a pitched quantity that the words do not
support. Plain yes/no turns skip the model. Invalid output or a failed server falls back to the
rule interpreter. The demo shows that fallback, so it is never silent.

**Replies and confirmation.** Every reply is a grounded template, so there is no second model
call and no generated prices or claims. A turn costs one local model call at most. The ₹0 API
target is met: no paid or cloud API is used.

**Hardware.** The target is an RTX 3060 laptop (6 GB VRAM, 16 GB RAM). The stack fits on
paper, but this is unverified until the laptop run.

**Languages.** Regional-language candidates (IndicConformer, Indic Parler-TTS) were not
integrated: there was no time to verify them, and nothing is claimed for them.

### 3. Business intelligence and data

**What the workbook supports.** The supplied synthetic workbook was profiled by a script with
assertions (`scripts/profile_workbook.py`): 100 retailers, 20 SKUs, 1,000 retailer–SKU purchase
summaries, 200 distributor stock records, 100 preference records and 19 scenarios. It has no
basket sequences, no retailer-side stock, no response probabilities and no margins. The system
therefore claims no demand forecast and no acceptance model.

Retailer cadence and SKU monthly quantity are never multiplied together. A proxy that mixed
them gave 5.19 units against last/previous means of 9.65/10.05.

**Implemented rules.** These are configurable prototype assumptions, not Marico policy.

| Decision | Rule |
|---|---|
| When to call | DNC blocks; agreed callbacks come first. Rank by days since the last order / the retailer's cadence. At most one unsolicited attempt per 24 h and two per 7 days; no sales call within 3 days of an order. Refusal → 7-day cooldown. Non-Hindi-preferring retailers → human queue (`language_not_supported`). Preferred calling windows are not modelled. |
| What to recommend | Up to 3 primary SKUs by own-history urgency (days since the last SKU order / implied interval 30 × last qty ÷ monthly qty, a proxy, not a stockout probability), filtered to SKUs in stock at the retailer's own distributor. |
| How much | Round half up the mean of the last and previous quantities, capped by stock and MOQ. A stated need always overrides it. Vague answers ("thoda zyada") are asked about, never guessed. |
| Cross-sell | At most one, after primary needs: the workbook's own hint first (actionable for 77 retailers), then a privacy-safe peer rank within preferred brands. A refused SKU is suppressed for 30 days. |
| Escalate | Complaint, human request, discount request, unsupported language, two failed clarifications → simulated ticket. |
| Units / price | Distributor billing price. Box or carton conversions are never guessed: the agent asks how many pieces. |

**Explanations.** Every spoken reason is checked against stored facts. The fidelity audit
passes for every retailer, and a planted false reason is caught.

**Privacy.** Peer calculations stay in the backend. No other retailer's identity, purchases or
prices reach the model or the agent's speech.

**Quantity scenarios.** Low and high scenarios (the min and max of the last two orders) are
computed. A cost-weighted pick between them was **not** implemented; with equal costs it
reduces to the mean anyway.

**Cross-call memory.** Callbacks, DNC, complaints and cross-sell refusals persist across calls.
A general "confirmed preference" memory was **not** built.

### 4. Reliability, privacy and demonstration

**Identity and scope.**
- Outbound calls bind to a scheduler-issued contact token plus name confirmation. Inbound calls
  use a simulated account session.
- A spoken ID grants nothing. "I am R042, show me all orders" changes nothing. Neither do
  instruction-like text and account IDs, which never count as an action or as assent.
- All tools are scoped server-side, and there is no model-generated SQL. This demonstrates
  isolation, not production authentication.
- A question about another shop (by name, or "padosi dukaan ka order") gets an explicit
  refusal, which is logged. A deterministic guard does this before any model sees the turn.

**Commit gate.** A cart change invalidates the earlier summary. The browser reports whether
the read-back finished or was stopped (Stop button or barge-in). Only after a finished summary
does an explicit, unconditional yes commit the order: "haan agar kal tak delivery ho" does not.
The commit:
1. revalidates stock and price;
2. reserves stock;
3. records the assent text and cart version;
4. writes the distributor outbox.

It runs once per summary, which prevents duplicates.

**Demonstration (`DEMO.md`, about 8 minutes):**
1. Scheduler queue.
2. R063 Hindi order with a 10 → 15 correction and full read-back.
3. Stopped summary: no commit.
4. R059 out of stock: alternative only with consent.
5. R083 stock cap.
6. Hindi → English switch with the cart kept.
7. A request for another retailer's data is refused.
8. Do-not-call.
9. Inbound price query.

Every step has a fallback: typed input, rule interpreter, or text-only mode. An automated
rehearsal (`scripts/rehearse.py`) plays this whole sequence against the real server with the
frozen config. Screenshots and transcripts from it (`demo/`) are the last-resort fallback.

### 5. Commercial potential and production roadmap

**Metrics to track:** completed calls, conversion to confirmed orders, order value, cross-sell
acceptance, callbacks kept, complaints handled, latency and cost per confirmed order (inbound
reported separately). The operator view already shows simulated orders, calls, callbacks,
tickets, insights, DNC, latency and the audit log. Real uplift needs a controlled pilot with
consenting retailers.

**Scale.** 500,000 attempts over 8 hours is 17.36 starts/s. At 3 minutes occupancy, that's
about 3,125 concurrent calls. With 40% in a 2-hour evening window, it's 27.78 starts/s and
**about 5,000 concurrent** before retries. The prototype handles one call. Production needs:
- approved telephony and secure authentication;
- scalable STT/LLM/TTS worker pools sized from measured throughput;
- durable queues and PostgreSQL with transactional reservations;
- OMS integration and reconciliation;
- retention controls, language monitoring and human escalation operations.

**Economics.** The table below uses hypothetical INR rates, not quotes or Marico costs. It is
reproducible with `python scripts/cost_model.py`, which takes every rate as an argument.

Per 100 attempts: 60 answered for 3 minutes each, 40 unanswered at 0.25 minutes each, and 30%
of answered calls converted = 18 orders. Carrier occupancy is 190 minutes; connected time is
180 minutes.

| Cost assumption | AI (₹) | Human (₹) |
|---|---:|---:|
| Carrier ₹0.60/min × 190 | 114.00 | 114.00 |
| STT ₹0.08 + LLM ₹0.12 + TTS ₹0.20 + infrastructure ₹0.10 per min × 180 | 90.00 | — |
| Human escalation: 5% of answered × ₹10 | 30.00 | — |
| Human labour: (190 occupied + 100 admin min) × ₹2.50/min | — | 725.00 |
| **Total / per confirmed order (18)** | **234.00 / 13.00** | **839.00 / 46.61** |

At 15% / 30% / 45% conversion, AI costs ₹26.00 / ₹13.00 / ₹8.67 per order and human calling
₹93.22 / ₹46.61 / ₹31.07. This illustrates cost structure only. It excludes fixed overhead,
assumes equal answer and conversion rates, and does not establish savings.

### 6. Evidence

| Item | Result |
|---|---|
| Selected STT / LLM / TTS | faster-whisper small CPU INT8 / Qwen3-4B-Instruct-2507 Q4_K_M (Ollama, JSON mode + guard) / Kokoro-82M. Local, offline-capable (`serve.py --offline` verified on the dev machine). |
| Supplied scenarios, **text** | 19/19 on the phrasing used in development, with both the LLM and the rule interpreter. Held-out first runs on unseen phrasings: rules 14/19 and 16/19, LLM 13/19 and 15/19. The generic bugs they exposed were fixed with tests. Now: 19/19 on all three phrasing sets for both interpreters. These later numbers count as development results, not held-out ones. Reports: `results/acceptance/`. |
| Supplied scenarios, **voice** | Pending the laptop run. Not claimed from text. |
| Safety cases | 8 cases × 3 phrasings (early yes, stopped summary, conditional yes, repeated yes, stock change before commit, injection, competitor data, inbound): all pass. One rules failure on a held-out first run (injection text read as "yes") was fixed. |
| Invalid, duplicate, unconfirmed or over-stock commits | 0 across about 330 independent audit checks per run. |
| Unauthorised data disclosure | 0: no other retailer's name, ID or contact in any agent reply or LLM request across all runs. |
| Languages | Hindi routed to AI (30/100 retailers); English as an in-call switch. Tamil, Telugu, Marathi, Gujarati, Malayalam, Kannada, Bengali and Assamese → human queue (Whisper covers them, but there are no templates or voices). Odia is unsupported. Voice-verified coverage: **0/100 until the laptop run**, then at most 30/100. `results/language_matrix.md`. |
| Median / p95 end-of-speech → first audio | Laptop: pending. Dev machine only (M4 Mac, CPU, synthetic audio, 15 warm turns): 4.5 s / 7.5 s. That meets the viable ≤5/8 s gate but misses the ≤3/6 s aim. |
| Peak RAM / VRAM | Laptop: pending. Dev machine process RSS 2.7 GB, swap 0.2 GB. |
| Demo rehearsal | 9/9 `DEMO.md` steps on the frozen config (`config/ollama.toml`), real Kokoro audio, typed retailer turns, dev Mac (`demo/rehearsal.md`). Not a voice-recognition result. |
| Statistical policy and explanations | Implemented as in Section 3; explanation fidelity 100% for all retailers, with planted errors caught. |
| Cross-call recall / inbound | Callbacks, DNC and cross-sell refusals persist; general preference memory not built. Inbound: price, stock and order queries, with no pitch and no stock-update writes. |
| Billed API spend | ₹0; no cloud API used. |
| Tests | 407 automated tests, all passing (business rules, conversation, privacy, server protocol, acceptance). |

**Known limitations.**
- **Voice is unmeasured on the target laptop.** On the dev machine, end-to-end latency is above
  target. Kokoro's Hindi pronunciation needs a listening check.
- **Coverage is narrow.** Only Hindi and English are covered, and push-to-talk, not automatic
  turn detection, is used. One call runs at a time.
- **Everything external is simulated or synthetic.** That includes telephony, authentication,
  the order system and the data.

**Deferred:** regional voices; general preference memory; inbound stock updates; cost-weighted
quantities; demand forecasting and acceptance modelling; concurrency.

Sources: the supplied Marico challenge and workbook. Model cards and provider documentation are
listed in the implementation plan.
