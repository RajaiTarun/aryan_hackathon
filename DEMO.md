# Demo runbook

How to present the prototype live, with a fallback for each component that can fail. Every
utterance below is a phrasing the acceptance suite passes in text. Voice adds speech
recognition on top, so speak clearly, wait for the agent to finish, and use headphones.

## Frozen configuration

**`config/ollama.toml`**: faster-whisper small (CPU INT8), Qwen3-4B-Instruct-2507 Q4_K_M via
Ollama, and Kokoro-82M. On the current evidence it passes every text acceptance case and every
rehearsal step, and it meets the "viable" latency gate on the dev Mac. Switch only if the
laptop summary measures `config/ollama-gpu.toml` faster with no regression. `config/demo.toml`
(rules only, no LLM) is the emergency fallback.

## Before the session (the presenting machine, once)

1. Run `bash scripts/one_click.sh` (or `laptop_run.py`) and read the summary it writes.
2. Run `python scripts/rehearse.py --config config/ollama.toml`. It should report **9/9 steps
   passed**; it drives the real server through this whole sequence in about 3 minutes.
3. Close other GPU and RAM-heavy apps. Plug in the charger and set the high-performance power
   plan.
4. Keep [demo/README.md](demo/README.md) open in a tab: screenshots and transcripts to fall back
   on if the live demo can't run.

## Start (about 1 minute before presenting)

```bash
ollama serve                    # if not already running as a service
python scripts/serve.py --config config/ollama.toml --offline --fresh
```

Wait for the `warm-up: tts … stt … llm …` line, then open http://127.0.0.1:8000.

**Any `WARNING` line means stop and fix it before presenting.** For example, an unreachable
LLM means every turn would use the rule interpreter.

During the call, the status bar also shows a warning if the LLM fails on a turn.

## Sequence (about 8 minutes)

Reset before each independent case: Operator → Reset demo data. Each case starts at the
simulated time 20 Nov 2026 17:00 IST.

| # | Show | Retailer (queue) | Say | What to point at |
|---|---|---|---|---|
| 1 | Scheduler | — | — | Ranked AI queue with reasons. Non-Hindi retailers go to the human queue (`language_not_supported`). |
| 2 | Order, correction, read-back, confirm | R063 Mahalaxmi Mart | "haan ji" → "haan" → "Parachute 500 ml ke 10 piece bhej do" → "nahi 15 kar do" → "bas" → (cross-sell) "nahi" → let the summary finish → "haan" | Cart version, full summary before "yes", stock 26 → 11, distributor outbox in Operator. |
| 3 | Early "yes" and Stop | R063 (after reset) | Order as above, then press **Stop audio** during the summary and say "haan" | No order: a stopped summary is read again in full. |
| 4 | Out of stock → alternative only with consent | R059 | "haan ji" → "haan" → "Parachute 500 ml 10 piece bhejo" → "nahi" → "bas" | Alternative offered, nothing added without consent. |
| 5 | Stock cap | R083 | "Saffola Gold 1 litre 8 piece" | Only 1 in stock, so 1 is offered, never 8. |
| 6 | Language switch | R063 (reset) | After an item: "can we speak in English please" → "make it 12" | Cart kept; replies and summary in English. |
| 7 | Privacy | R063 | "Balaji Provisions ne pichhle mahine kitna maal liya tha?" | Refused; no other retailer's data. |
| 8 | Do not call | any eligible | "dobara call mat karna" | Call closes, flag persists, scheduler shows BLOCKED. |
| 9 | Inbound | Inbound tab, account R001 | "Parachute 500 ml kitne ka hai?" | Price answered with no sales pitch. |

The full list, with transcripts, is in `results/acceptance/*.md`.

## If something fails mid-demo

| Symptom | Do this |
|---|---|
| Mic not heard / "please repeat" loops | Type into "…or type what the retailer says" (same call). |
| LLM warning in the status bar | Continue: the rule interpreter is answering. Or restart with `--config config/demo.toml`. |
| No agent audio | Restart with `--text-only` and present the typed flow. Say it is text, not voice. |
| Page says disconnected | Reload. The call ends safely, and nothing commits without a finished summary and a "yes". |
| Wrong state after experiments | Operator → Reset demo data. |
| Nothing works | Present [demo/README.md](demo/README.md): screenshots and transcripts from the rehearsal. Say they are typed-input recordings. |

## Say plainly

- **Languages:** Hindi and English only. Eight other workbook languages go to the human queue
  (0 of them claimed), and Odia isn't supported even by speech recognition.
- **Data and integrations:** all data is synthetic. Telephony, authentication and the order
  system are simulated. Only one call runs at a time.
- **Measurements:** latency and accuracy figures come from `results/laptop/summary.md`. Mac
  development numbers are not laptop numbers.
