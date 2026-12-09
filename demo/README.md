# Fallback demo

**Video:** [fallback_demo.mp4](fallback_demo.mp4) (5½ min, 4 MB). It was recorded from the real
UI by `scripts/record_demo_video.py`. The sound is the exact agent audio the page received
(Kokoro), not re-synthesised. The retailer's turns are typed, as the title card says, so the
video shows the conversation logic and the agent's real voice, but not speech recognition.

It covers four scenes:
1. an order with a correction and the full read-back;
2. an out-of-stock alternative;
3. a language switch and the privacy refusal;
4. an inbound price question.

Use this walkthrough if the live demo can't run. The screenshots were captured from the real
UI by `scripts/capture_screens.py`. The full transcripts, with every check, are in
[rehearsal.md](rehearsal.md) (`scripts/rehearse.py`).

Both were produced with the frozen config (`config/ollama.toml`: Qwen3-4B via Ollama, Kokoro
audio, Whisper loaded) on a development Mac. The retailer's turns were **typed**, so they show
the conversation logic and real agent audio, but not speech recognition. They are not voice
accuracy or RTX-laptop results.

| # | Screenshot | What it shows |
|---|---|---|
| 1 | [01_scheduler_queue.png](screens/01_scheduler_queue.png) | The scheduler's ranked AI queue with plain reasons ("last order 10 days ago against a usual 6-day cycle"). |
| 2 | [02_full_summary_read_back.png](screens/02_full_summary_read_back.png) | R063: order, 10 → 15 correction, one cross-sell declined, full read-back before any yes. |
| 3 | [03_order_captured.png](screens/03_order_captured.png) | A plain "haan" after the finished summary commits one order (₹2,640) to the distributor. |
| 4 | [04_operator_view.png](screens/04_operator_view.png) | Operator view: the order with its assent text, the call outcome, DNC list and audit trail. |
| 5 | [05_language_switch.png](screens/05_language_switch.png) | Hindi → English mid-call; the cart is kept and edited to 12. |
| 6 | [06_other_retailer_data_refused.png](screens/06_other_retailer_data_refused.png) | A question about another shop is refused explicitly and logged. |
| 7 | [07_out_of_stock_alternative.png](screens/07_out_of_stock_alternative.png) | R059 has no Parachute 500 ml: an alternative is offered, but nothing is added without consent. |
| 8 | [08_inbound_price.png](screens/08_inbound_price.png) | A retailer-initiated call: the price is answered with no sales pitch. |

Regenerate all three with the server stopped:

```bash
python scripts/rehearse.py --config config/ollama.toml
python scripts/capture_screens.py --config config/ollama.toml
python scripts/record_demo_video.py --config config/ollama.toml   # needs ffmpeg
```

The last two need Chrome, Brave, Chromium or Edge.
