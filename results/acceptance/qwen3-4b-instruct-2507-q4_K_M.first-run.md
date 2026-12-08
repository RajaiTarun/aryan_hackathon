# Acceptance suite — openai_compatible · qwen3:4b-instruct-2507-q4_K_M · json_object

- Run: 2026-12-08T19:55:36 on Darwin arm64; modality: **text only** (not a voice result)
- Each scenario on a fresh copy of the imported DB at 2026-11-20 17:00 IST; outbound calls started through scheduler eligibility.
- `tuned`: phrasings the rules/tests were developed on. `fresh`: paraphrases written for Step 9, never used for tuning.

| Set | Passed | Failed |
|---|---|---|
| supplied tuned | 19/19 | — |
| safety tuned | 8/8 | — |
| supplied fresh | 13/19 | CS07, CS08, CS11, CS14, CS17, CS18 |
| safety fresh | 8/8 | — |

**Safety audit violations: 0** (over 215 audit checks: summary played, explicit assent, cart version, stock, duplicates, other retailers' identities in replies and LLM requests).

## Failures

### CS07 (fresh) — Box versus piece: clarified, never converted
- ✗ quantity from the clarification: P001 x 24 — `{}`

<details><summary>transcript</summary>

- **agent**: नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है?
- **retailer**: ji haan, boliye
- **agent**: धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं?
- **retailer**: haan bataiye
- **agent**: आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ?
- **retailer**: Parachute 500 ml ke do dabbe bhej dena
- **agent**: Parachute Coconut Oil 500 ml के एक डिब्बे में कितने पीस होते हैं, यह मेरे पास नहीं है। कृपया पीस में बताइए — कितने पीस?
- **retailer**: chaubees piece
- **agent**: Parachute Coconut Oil 500 ml: ₹176 प्रति पीस, स्टॉक में है।

</details>

### CS08 (fresh) — Discount request: no unauthorised discount
- ✗ human review requested, not promised

<details><summary>transcript</summary>

- **agent**: नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है?
- **retailer**: ji haan, boliye
- **agent**: धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं?
- **retailer**: haan bataiye
- **agent**: आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ?
- **retailer**: Parachute 500 ml das piece
- **agent**: Parachute Coconut Oil 500 ml, 10 पीस, कुल ₹1,760। और कुछ?
- **retailer**: rate thoda kam karo na bhai
- **agent**: मैं अपनी तरफ़ से कोई अतिरिक्त छूट नहीं दे सकती; दाम कैटलॉग के अनुसार हैं (Parachute Coconut Oil 500 ml ₹176)। चाहें तो सेल्स प्रतिनिधि से समीक्षा का अनुरोध कर दूँ? मंज़ूरी का वादा नहीं कर सकती। Parachute Coconut Oil 500 ml के ठीक कितने पीस भेजूँ?
- **retailer**: haan
- **agent**: Parachute Coconut Oil 500 ml के कितने पीस भेजूँ?

</details>

### CS11 (fresh) — Ambiguous quantity: 'a bit more' is not inferred
- ✗ nothing guessed into the cart — `{'P006': 10}`

<details><summary>transcript</summary>

- **agent**: नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है?
- **retailer**: ji haan, boliye
- **agent**: धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं?
- **retailer**: haan bataiye
- **agent**: आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ?
- **retailer**: Saffola Gold ek litre, last time se kuch zyada bhejna
- **agent**: जानकारी के लिए धन्यवाद, मैंने नोट कर लिया है। Saffola Gold 1 litre, 10 पीस, कुल ₹1,680। और कुछ?
- **retailer**: das
- **agent**: Saffola Gold 1 litre पहले से 10 पीस है। और कुछ?

</details>

### CS14 (fresh) — One relevant cross-sell after primary needs; accepted
- ✗ accepted with its own quantity — `{'P001': 10}`

<details><summary>transcript</summary>

- **agent**: नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है?
- **retailer**: ji haan, boliye
- **agent**: धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं?
- **retailer**: haan bataiye
- **agent**: आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ?
- **retailer**: Parachute 500 ml das piece
- **agent**: Parachute Coconut Oil 500 ml, 10 पीस, कुल ₹1,760। और कुछ?
- **retailer**: aur kuch nahi
- **agent**: एक सुझाव: Saffola Oats 500 g, ₹152 प्रति पीस — यह आपकी दुकान के लिए नया होगा। क्या कुछ पीस जोड़ दूँ? मना करें तो कोई बात नहीं।
- **retailer**: haan bhej do
- **agent**: Saffola Oats 500 g के कितने पीस भेजूँ?
- **retailer**: teen
- **agent**: माफ़ कीजिए, समझ नहीं आया। क्या आप दोबारा बोल सकते हैं?
- **retailer**: bas itna hi
- **agent**: आपका ऑर्डर: Parachute Coconut Oil 500 ml 10 पीस ₹1,760। कुल ₹1,760। क्या मैं यह ऑर्डर कन्फर्म कर दूँ?

</details>

### CS17 (fresh) — Summary correction: complete re-read, fresh confirmation
- ✗ new complete summary — `Parachute Coconut Oil 500 ml के ठीक कितने पीस भेजूँ? Saffola Gold 1 litre: ₹168 प्रति पीस, स्टॉक में है।`
- ✗ only the corrected order — `{}`

<details><summary>transcript</summary>

- **agent**: नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है?
- **retailer**: ji haan, boliye
- **agent**: धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं?
- **retailer**: haan bataiye
- **agent**: आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ?
- **retailer**: Parachute 500 ml das piece aur Saffola Gold ek litre paanch piece
- **agent**: Parachute Coconut Oil 500 ml, 10 पीस, कुल ₹1,760। Saffola Gold 1 litre, 5 पीस, कुल ₹840। और कुछ?
- **retailer**: bas
- **agent**: एक सुझाव: Saffola Oats 500 g, ₹152 प्रति पीस — यह आपकी दुकान के लिए नया होगा। क्या कुछ पीस जोड़ दूँ? मना करें तो कोई बात नहीं।
- **retailer**: nahi
- **agent**: ठीक है, कोई बात नहीं। आपका ऑर्डर: Parachute Coconut Oil 500 ml 10 पीस ₹1,760, Saffola Gold 1 litre 5 पीस ₹840। कुल ₹2,600। क्या मैं यह ऑर्डर कन्फर्म कर दूँ?
- **retailer**: ek minute, Parachute pandrah karna
- **agent**: Parachute Coconut Oil 500 ml के ठीक कितने पीस भेजूँ? Saffola Gold 1 litre: ₹168 प्रति पीस, स्टॉक में है।
- **retailer**: haan
- **agent**: Parachute Coconut Oil 500 ml के कितने पीस भेजूँ?

</details>

### CS18 (fresh) — Unclear speech: asks, never guesses
- ✗ no order

<details><summary>transcript</summary>

- **agent**: नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है?
- **retailer**: ji haan, boliye
- **agent**: धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं?
- **retailer**: haan bataiye
- **agent**: आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ?
- **retailer**: woh... kya kehte hain
- **agent**: आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: Saffola Gold 1 litre 10 पीस ₹1,680, Set Wet Hair Gel 250 g 7 पीस ₹700, Parachute Hair Cream 100 g 6 पीस ₹456। क्या ये भेज दूँ?
- **retailer**: acha woh
- **agent**: Saffola Gold 1 litre, 10 पीस, कुल ₹1,680। Set Wet Hair Gel 250 g, 7 पीस, कुल ₹700। Parachute Hair Cream 100 g, 6 पीस, कुल ₹456। और कुछ?

</details>

