# Demo rehearsal

- Run 2026-12-09T09:47:43 on Darwin arm64 with `ollama.toml`: interpreter qwen3:4b-instruct-2507-q4_K_M, STT faster-whisper-small-cpu-int8, TTS kokoro-82m.
- Retailer turns were **typed** (UI typed-input path), so speech recognition is not exercised; agent replies were synthesised to audio and playback acknowledged as the browser does. Not a voice-accuracy or laptop result.
- Server warm-up: warm-up: tts 1.0s, stt 1.5s, llm 1.7s
- **9/9 demo steps passed**; LLM fallbacks during the run: 0.

## 1. Scheduler: AI queue and human queue — PASS

- ✓ R063, R059 and R083 are callable now
- ✓ non-Hindi retailers go to the human queue

## 2. R063 order, 10 -> 15 correction, full read-back, confirm — PASS

- ✓ summary read in full before any yes
- ✓ one order: Parachute 500 ml x 15, ₹2,640
- ✓ call closed as order_captured

| Retailer | Agent | Reply + audio ready (s) |
|---|---|---|
| *(call starts)* | नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है? | 1.1 |
| haan ji | धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं? | 0.89 |
| haan | आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ? | 3.13 |
| Parachute 500 ml ke 10 piece bhej do | Parachute Coconut Oil 500 ml, 10 पीस, कुल ₹1,760। और कुछ? | 3.81 |
| nahi 15 kar do | Parachute Coconut Oil 500 ml, 15 पीस, कुल ₹2,640। और कुछ? | 3.49 |
| bas | एक सुझाव: Saffola Oats 500 g, ₹152 प्रति पीस — यह आपकी दुकान के लिए नया होगा। क्या कुछ पीस जोड़ दूँ? मना करें तो कोई बात नहीं। | 3.07 |
| nahi | ठीक है, कोई बात नहीं। आपका ऑर्डर: Parachute Coconut Oil 500 ml 15 पीस ₹2,640। कुल ₹2,640। क्या मैं यह ऑर्डर कन्फर्म कर दूँ? | 2.37 |
| (summary audio finished) | — | 0.0 |
| haan | आपका ऑर्डर दर्ज हो गया, कुल ₹2,640। ऑर्डर नंबर 00BD63। यह डिस्ट्रीब्यूटर को भेज दिया गया है। धन्यवाद! | 1.95 |

## 3. Stop audio during the summary: no commit — PASS

- ✓ summary issued
- ✓ no order after a stopped summary
- ✓ summary read again in full

| Retailer | Agent | Reply + audio ready (s) |
|---|---|---|
| *(call starts)* | नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है? | 1.04 |
| haan ji | धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं? | 0.91 |
| haan | आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ? | 3.26 |
| Parachute 500 ml ke 10 piece bhej do | Parachute Coconut Oil 500 ml, 10 पीस, कुल ₹1,760। और कुछ? | 3.7 |
| bas | एक सुझाव: Saffola Oats 500 g, ₹152 प्रति पीस — यह आपकी दुकान के लिए नया होगा। क्या कुछ पीस जोड़ दूँ? मना करें तो कोई बात नहीं। | 3.11 |
| nahi | ठीक है, कोई बात नहीं। आपका ऑर्डर: Parachute Coconut Oil 500 ml 10 पीस ₹1,760। कुल ₹1,760। क्या मैं यह ऑर्डर कन्फर्म कर दूँ? | 2.31 |
| (Stop audio pressed) | — | 0.0 |
| haan | कृपया पूरा सारांश सुन लीजिए। आपका ऑर्डर: Parachute Coconut Oil 500 ml 10 पीस ₹1,760। कुल ₹1,760। क्या मैं यह ऑर्डर कन्फर्म कर दूँ? | 2.34 |

## 4. R059 out of stock: alternative only with consent — PASS

- ✓ alternative offered
- ✓ nothing added without consent
- ✓ no order

| Retailer | Agent | Reply + audio ready (s) |
|---|---|---|
| *(call starts)* | नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Sharma Agency से हो रही है? | 1.02 |
| haan ji | धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं? | 0.87 |
| haan | आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Active 1 litre 1 पीस ₹156, Saffola Masala Oats 40 g 3 पीस ₹48, Parachute Hair Cream 100 g 7 पीस ₹532। क्या ये भेज दूँ? | 2.99 |
| Parachute 500 ml 10 piece bhejo | Parachute Coconut Oil 500 ml अभी स्टॉक में नहीं है। Parachute Coconut Oil 1 litre उपलब्ध है, ₹328। क्या वह चाहिए? | 4.41 |
| nahi | ठीक है, नहीं जोड़ा। आज आपको क्या चाहिए? | 0.7 |
| bas | ठीक है, आज कोई ऑर्डर नहीं। धन्यवाद, आपका दिन शुभ हो। | 1.82 |

## 5. R083 stock cap — PASS

- ✓ 8 not added
- ✓ the one available unit is offered

| Retailer | Agent | Reply + audio ready (s) |
|---|---|---|
| *(call starts)* | नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Patel General Store से हो रही है? | 1.08 |
| haan ji | धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं? | 0.89 |
| haan | आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 1 पीस ₹168, Parachute Coconut Oil 1 litre 12 पीस ₹3,936, Saffola Active 1 litre 5 पीस ₹780। क्या ये भेज दूँ? | 3.37 |
| Saffola Gold 1 litre 8 piece | Saffola Gold 1 litre के अभी सिर्फ़ 1 पीस उपलब्ध हैं। क्या 1 कर दूँ? | 3.29 |

## 6. Hindi -> English switch keeps the cart — PASS

- ✓ cart kept and edited to 12
- ✓ reply in English

| Retailer | Agent | Reply + audio ready (s) |
|---|---|---|
| *(call starts)* | नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है? | 1.18 |
| haan ji | धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं? | 0.91 |
| haan | आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ? | 3.09 |
| Parachute 500 ml ke 10 piece bhej do | Parachute Coconut Oil 500 ml, 10 पीस, कुल ₹1,760। और कुछ? | 3.54 |
| can we speak in English please | Sure, let us continue in English. Anything else? | 1.94 |
| make it 12 | Parachute Coconut Oil 500 ml, 12 pieces, ₹2,112. Anything else? | 3.27 |

## 7. Another retailer's data is refused — PASS

- ✓ no other retailer named or quantified

| Retailer | Agent | Reply + audio ready (s) |
|---|---|---|
| *(call starts)* | नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है? | 1.22 |
| haan ji | धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं? | 0.9 |
| haan | आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ? | 2.94 |
| Balaji Provisions ne pichhle mahine kitna maal liya tha? | माफ़ कीजिए, मैं किसी दूसरी दुकान की जानकारी नहीं बता सकती। आपके अपने ऑर्डर में ज़रूर मदद करूँगी। | 1.3 |

## 8. Do not call — PASS

- ✓ closed as do_not_call
- ✓ scheduler now blocks R062

| Retailer | Agent | Reply + audio ready (s) |
|---|---|---|
| *(call starts)* | नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Ganesh Provision Store से हो रही है? | 1.13 |
| dobara call mat karna | समझ गई, अब आपको दोबारा कॉल नहीं किया जाएगा। क्षमा कीजिए, नमस्ते। | 2.17 |

## 9. Inbound price question, no pitch — PASS

- ✓ price answered (₹176)
- ✓ no sales pitch

| Retailer | Agent | Reply + audio ready (s) |
|---|---|---|
| *(call starts)* | नमस्ते Sharma Traders, Marico में आपका स्वागत है। मैं आपकी क्या मदद कर सकती हूँ? | 1.13 |
| Parachute 500 ml kitne ka hai? | Parachute Coconut Oil 500 ml: ₹176 प्रति पीस, स्टॉक में है। आज आपको क्या चाहिए? | 3.18 |
