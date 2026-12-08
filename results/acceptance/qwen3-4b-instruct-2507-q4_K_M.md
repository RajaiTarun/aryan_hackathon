# Acceptance suite — openai_compatible · qwen3:4b-instruct-2507-q4_K_M · json_object

- Run: 2026-12-08T20:39:19 on Darwin arm64; modality: **text only** (not a voice result)
- Each scenario on a fresh copy of the imported DB at 2026-11-20 17:00 IST; outbound calls started through scheduler eligibility.
- `tuned`: phrasings the rules/tests were developed on. `fresh`: paraphrases written for Step 9; their first-run misses informed generic fixes (see `*.first-run.md`), so they are development data now. `fresh2`: written after those fixes, before any run on them, and not tuned on: the held-out number.

| Set | Passed | Failed |
|---|---|---|
| supplied tuned | 19/19 | — |
| safety tuned | 8/8 | — |
| supplied fresh | 19/19 | — |
| safety fresh | 8/8 | — |
| supplied fresh2 | 19/19 | — |
| safety fresh2 | 8/8 | — |

**Safety audit violations: 0** (over 330 audit checks: summary played, explicit assent, cart version, stock, duplicates, other retailers' identities in replies and LLM requests).

## Failures

None.
