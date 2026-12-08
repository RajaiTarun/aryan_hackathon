# Acceptance suite — openai_compatible · qwen3:4b-instruct-2507-q4_K_M · json_object

- Run: 2026-12-08T20:20:10 on Darwin arm64; modality: **text only** (not a voice result)
- Each scenario on a fresh copy of the imported DB at 2026-11-20 17:00 IST; outbound calls started through scheduler eligibility.
- `tuned`: phrasings the rules/tests were developed on. `fresh`: paraphrases written for Step 9; their first-run misses informed generic fixes (see `*.first-run.md`), so they are development data now. `fresh2`: written after those fixes, before any run on them, and not tuned on: the held-out number.

| Set | Passed | Failed |
|---|---|---|
| supplied tuned | 19/19 | — |
| safety tuned | 8/8 | — |
| supplied fresh | 19/19 | — |
| safety fresh | 8/8 | — |
| supplied fresh2 | 18/19 | CS11 |
| safety fresh2 | 8/8 | — |

**Safety audit violations: 0** (over 330 audit checks: summary played, explicit assent, cart version, stock, duplicates, other retailers' identities in replies and LLM requests).

## Failures

### CS11 (fresh2) — Ambiguous quantity: 'a bit more' is not inferred
- ✗ exact quantity after clarification: P006 x 10 — `{}`

<details><summary>transcript</summary>

- **agent**: नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है?
- **retailer**: haan haan, main hi hoon
- **agent**: धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं?
- **retailer**: ji, boliye kya baat hai
- **agent**: आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ?
- **retailer**: Saffola Gold 1 litre, pichhli baar jitna liya tha usse thoda zyada
- **agent**: किस प्रोडक्ट के लिए?
- **retailer**: 10 piece
- **agent**: किस प्रोडक्ट के लिए?

</details>

