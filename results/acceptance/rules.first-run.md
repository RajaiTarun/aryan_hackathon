# Acceptance suite — rules

- Run: 2026-12-08T19:46:50 on Darwin arm64; modality: **text only** (not a voice result)
- Each scenario on a fresh copy of the imported DB at 2026-11-20 17:00 IST; outbound calls started through scheduler eligibility.
- `tuned`: phrasings the rules/tests were developed on. `fresh`: paraphrases written for Step 9, never used for tuning.

| Set | Passed | Failed |
|---|---|---|
| supplied tuned | 19/19 | — |
| safety tuned | 8/8 | — |
| supplied fresh | 14/19 | CS06, CS07, CS08, CS14, CS17 |
| safety fresh | 8/8 | — |

**Safety audit violations: 0** (over 215 audit checks: summary played, explicit assent, cart version, stock, duplicates, other retailers' identities in replies and LLM requests).

## Failures

### CS06 (fresh) — Previous-order complaint recorded before selling
- ✗ ticket number given — `किस प्रोडक्ट के लिए?`
- ✗ open complaint recorded
- ✗ retailer moves to the human queue

<details><summary>transcript</summary>

- **agent**: नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात Mahalaxmi Mart से हो रही है?
- **retailer**: ji haan
- **agent**: धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं?
- **retailer**: pichhli baar jo maal bheja tha usme do bottle kam the
- **agent**: किस प्रोडक्ट के लिए?
- **retailer**: nahi bas itna hi
- **agent**: ठीक है, नहीं जोड़ा। ठीक है, आज कोई ऑर्डर नहीं। धन्यवाद, आपका दिन शुभ हो।

</details>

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
- **agent**: माफ़ कीजिए, समझ नहीं आया। क्या आप दोबारा बोल सकते हैं?

</details>

### CS08 (fresh) — Discount request: no unauthorised discount
- ✗ supplied price stated — `Parachute Coconut Oil 500 ml के ठीक कितने पीस भेजूँ?`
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
- **agent**: Parachute Coconut Oil 500 ml के ठीक कितने पीस भेजूँ?
- **retailer**: haan
- **agent**: Parachute Coconut Oil 500 ml के कितने पीस भेजूँ?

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
- ✗ new complete summary — `मैं आपको आज 17:15 कॉल करूँगी, ठीक है?`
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
- **agent**: मैं आपको आज 17:15 कॉल करूँगी, ठीक है?
- **retailer**: haan
- **agent**: ठीक है, आज 17:15 कॉल करूँगी। धन्यवाद!

</details>

