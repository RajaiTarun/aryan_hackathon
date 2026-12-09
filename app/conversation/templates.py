"""Grounded reply templates (plan V5 §4.1). Every number and name comes from the backend.

Hindi is written in Devanagari (what Hindi TTS voices expect) with catalogue names kept in
Latin script; English is the in-call switch language. Other languages fall back to English
text, and the scheduler only routes AI calls to verified languages.
"""

from __future__ import annotations

from datetime import datetime

from app.domain.money import format_inr

SUPPORTED = ("Hindi", "English")

T: dict[str, dict[str, str]] = {
    # ------------------------------------------------------------------ opening / identity
    "greet_outbound": {
        "Hindi": "नमस्ते, मैं Marico की ओर से बोल रही हूँ। क्या मेरी बात {name} से हो रही है?",
        "English": "Hello, I am calling on behalf of Marico. Am I speaking with {name}?"},
    "greet_inbound": {
        "Hindi": "नमस्ते {name}, Marico में आपका स्वागत है। मैं आपकी क्या मदद कर सकती हूँ?",
        "English": "Hello {name}, welcome to Marico. How can I help you?"},
    "confirm_identity_first": {
        "Hindi": "माफ़ कीजिए, पहले बता दीजिए — क्या मेरी बात {name} से हो रही है?",
        "English": "Sorry, before we continue — am I speaking with {name}?"},
    "ask_permission": {
        "Hindi": "धन्यवाद। क्या अभी दो मिनट ऑर्डर के बारे में बात कर सकते हैं?",
        "English": "Thank you. Do you have two minutes to talk about your order?"},
    "wrong_party": {
        "Hindi": "माफ़ कीजिए, लगता है गलत नंबर लग गया। आपका समय लेने के लिए क्षमा। धन्यवाद।",
        "English": "Sorry, I seem to have the wrong number. Apologies for the trouble. Goodbye."},
    # ------------------------------------------------------------------ recommendations
    "pitch": {
        "Hindi": "आपके पिछले ऑर्डर के हिसाब से इनका समय हो गया है: {items}। क्या ये भेज दूँ?",
        "English": "Based on your past orders, these are due: {items}. Shall I add them?"},
    "pitch_none": {
        "Hindi": "आज आपको क्या चाहिए?",
        "English": "What would you like to order today?"},
    "cross_sell": {
        "Hindi": "एक सुझाव: {product}, {price} प्रति पीस — {why}। क्या कुछ पीस जोड़ दूँ? मना करें तो कोई बात नहीं।",
        "English": "One suggestion: {product} at {price} each — {why}. Would you like to add some? No problem if not."},
    "why_new": {"Hindi": "यह आपकी दुकान के लिए नया होगा", "English": "it would be new for your shop"},
    "why_peers": {"Hindi": "आपके जैसी दुकानों में यह अच्छा चलता है",
                  "English": "it sells well in shops like yours"},
    "why_trade_up": {"Hindi": "200 ml अभी स्टॉक में नहीं है, यह बड़ा पैक उपलब्ध है",
                     "English": "the 200 ml pack is out of stock and this larger pack is available"},
    "cross_sell_declined": {"Hindi": "ठीक है, कोई बात नहीं।", "English": "Sure, no problem."},
    # ------------------------------------------------------------------ cart
    "added": {"Hindi": "{product}, {qty} पीस, कुल {total}।",
              "English": "{product}, {qty} pieces, {total}."},
    "removed": {"Hindi": "{product} हटा दिया।", "English": "Removed {product}."},
    "not_in_cart": {"Hindi": "{product} ऑर्डर में नहीं है।", "English": "{product} is not in the order."},
    "no_change": {"Hindi": "{product} पहले से {qty} पीस है।",
                  "English": "{product} is already {qty} pieces."},
    "ask_quantity": {"Hindi": "{product} के कितने पीस भेजूँ?{last}",
                     "English": "How many pieces of {product}?{last}"},
    "last_qty": {"Hindi": " पिछली बार आपने {qty} लिए थे।", "English": " Last time you took {qty}."},
    "ask_product": {"Hindi": "किस प्रोडक्ट के लिए?", "English": "Which product is that for?"},
    "choose_pack": {"Hindi": "{line} के कौन से पैक? {options}",
                    "English": "Which pack of {line}? {options}"},
    "choose_variant": {"Hindi": "कौन सा प्रोडक्ट? {options}", "English": "Which product? {options}"},
    "pack_unavailable": {"Hindi": "{requested} का पैक नहीं आता। उपलब्ध पैक: {options}",
                         "English": "There is no {requested} pack. Available packs: {options}"},
    "volume_offer": {
        "Hindi": "{requested} के लिए {packs}, कुल {total}। क्या यह जोड़ दूँ?",
        "English": "For {requested}: {packs}, total {total}. Shall I add that?"},
    "pack_count": {"Hindi": "{product} के {n} पैक", "English": "{n} packs of {product}"},
    "not_found": {"Hindi": "माफ़ कीजिए, यह प्रोडक्ट समझ नहीं आया। प्रोडक्ट का नाम और पैक दोबारा बताइए?",
                  "English": "Sorry, I did not catch the product. Could you repeat the name and pack?"},
    "box_unknown": {
        "Hindi": "{product} के एक डिब्बे में कितने पीस होते हैं, यह मेरे पास नहीं है। कृपया पीस में बताइए — कितने पीस?",
        "English": "I do not have the box size for {product}. Please tell me in pieces — how many pieces?"},
    "dozen_note": {"Hindi": "{n} दर्जन = {qty} पीस।", "English": "{n} dozen = {qty} pieces."},
    "out_of_stock": {"Hindi": "{product} अभी स्टॉक में नहीं है।", "English": "{product} is out of stock right now."},
    "offer_alternative": {"Hindi": " {alt} उपलब्ध है, {price}। क्या वह चाहिए?",
                          "English": " {alt} is available at {price}. Would you like that instead?"},
    "no_alternative": {"Hindi": "", "English": ""},
    "exceeds_stock": {
        "Hindi": "{product} के अभी सिर्फ़ {available} पीस उपलब्ध हैं। क्या {available} कर दूँ?",
        "English": "Only {available} pieces of {product} are available. Shall I make it {available}?"},
    "below_moq": {"Hindi": "{product} का न्यूनतम ऑर्डर {moq} पीस है।",
                  "English": "The minimum order for {product} is {moq} pieces."},
    "vague_quantity": {
        "Hindi": "{product} पिछली बार {qty} लिए थे। इस बार ठीक कितने पीस भेजूँ?",
        "English": "Last time you took {qty} of {product}. Exactly how many this time?"},
    "vague_no_history": {"Hindi": "{product} के ठीक कितने पीस भेजूँ?",
                         "English": "Exactly how many pieces of {product}?"},
    "same_as_last": {"Hindi": "{product} पिछली बार {qty} पीस। क्या {qty} कर दूँ?",
                     "English": "{product}: last time {qty} pieces. Shall I make it {qty}?"},
    "not_added": {"Hindi": "ठीक है, नहीं जोड़ा।", "English": "Okay, not added."},
    "anything_else": {"Hindi": "और कुछ?", "English": "Anything else?"},
    "what_needed": {"Hindi": "ठीक है। आपको क्या चाहिए?", "English": "Okay. What do you need?"},
    # ------------------------------------------------------------------ queries
    "price": {"Hindi": "{product}: {price} प्रति पीस, {stock}।", "English": "{product}: {price} each, {stock}."},
    "in_stock": {"Hindi": "स्टॉक में है", "English": "in stock"},
    "low_stock": {"Hindi": "सिर्फ़ {n} पीस बचे हैं", "English": "only {n} left"},
    "no_stock": {"Hindi": "अभी स्टॉक में नहीं", "English": "out of stock"},
    # ------------------------------------------------------------------ summary / confirmation
    "summary": {
        "Hindi": "आपका ऑर्डर: {lines}। कुल {total}। क्या मैं यह ऑर्डर कन्फर्म कर दूँ?",
        "English": "Your order: {lines}. Total {total}. Shall I confirm this order?"},
    "summary_line": {"Hindi": "{product} {qty} पीस {total}", "English": "{product}, {qty} pieces, {total}"},
    "hear_full_summary": {"Hindi": "कृपया पूरा सारांश सुन लीजिए।",
                          "English": "Please hear the complete summary first."},
    "summary_changed": {"Hindi": "बदलाव कर दिया।", "English": "Updated."},
    "explicit_yes": {"Hindi": "कृपया साफ़ बताइए — ऑर्डर कन्फर्म करूँ, हाँ या नहीं?",
                     "English": "Please say clearly — shall I confirm the order, yes or no?"},
    "what_to_change": {"Hindi": "ठीक है, क्या बदलना है?", "English": "Okay, what should I change?"},
    "order_captured": {
        "Hindi": "आपका ऑर्डर दर्ज हो गया, कुल {total}। ऑर्डर नंबर {ref}। यह डिस्ट्रीब्यूटर को भेज दिया गया है। धन्यवाद!",
        "English": "Your order is placed, total {total}. Order reference {ref}. It has been sent to the distributor. Thank you!"},
    "stock_changed": {"Hindi": "माफ़ कीजिए, इसी बीच स्टॉक बदल गया।", "English": "Sorry, stock changed in the meantime."},
    "price_changed": {"Hindi": "माफ़ कीजिए, इसी बीच दाम बदल गया।", "English": "Sorry, a price changed in the meantime."},
    "empty_close": {"Hindi": "ठीक है, आज कोई ऑर्डर नहीं। धन्यवाद, आपका दिन शुभ हो।",
                    "English": "Okay, no order today. Thank you, have a good day."},
    # ------------------------------------------------------------------ outcomes
    "ask_callback_time": {"Hindi": "कोई बात नहीं। किस समय कॉल करूँ?",
                          "English": "No problem. What time should I call back?"},
    "callback_one": {"Hindi": "मैं आपको {when} कॉल करूँगी, ठीक है?",
                     "English": "I will call you {when}. Is that okay?"},
    "callback_two": {"Hindi": "{a} या {b} — कब कॉल करूँ?", "English": "{a} or {b} — which is better?"},
    "callback_done": {"Hindi": "ठीक है, {when} कॉल करूँगी। धन्यवाद!",
                      "English": "Done, I will call you {when}. Thank you!"},
    "callback_failed": {"Hindi": "माफ़ कीजिए, वह समय नहीं ले सकती। कोई और समय बताइए?",
                        "English": "Sorry, I cannot book that time. Could you suggest another time?"},
    "busy_close": {"Hindi": "कोई बात नहीं, धन्यवाद। नमस्ते।", "English": "No problem, thank you. Goodbye."},
    "decline_close": {"Hindi": "बिल्कुल, कोई बात नहीं। आपका समय देने के लिए धन्यवाद।",
                      "English": "Of course, no problem. Thank you for your time."},
    "no_need_close": {"Hindi": "समझ गई, आज ज़रूरत नहीं है। धन्यवाद, नमस्ते।",
                      "English": "Understood, nothing needed today. Thank you, goodbye."},
    "dnc_close": {"Hindi": "समझ गई, अब आपको दोबारा कॉल नहीं किया जाएगा। क्षमा कीजिए, नमस्ते।",
                  "English": "Understood, you will not be called again. Sorry for the trouble, goodbye."},
    "complaint": {
        "Hindi": "मुझे खेद है। आपकी शिकायत दर्ज कर ली है, टिकट {ticket}। टीम आपसे संपर्क करेगी।",
        "English": "I am sorry about that. Your complaint is recorded, ticket {ticket}. The team will contact you."},
    "after_complaint": {"Hindi": " क्या आज कोई ऑर्डर भी देना चाहेंगे?",
                        "English": " Would you also like to place an order today?"},
    "human": {
        "Hindi": "ज़रूर। मैंने सेल्स प्रतिनिधि के लिए अनुरोध दर्ज कर दिया है, टिकट {ticket}। वे आपसे संपर्क करेंगे। धन्यवाद।",
        "English": "Of course. I have requested a sales representative, ticket {ticket}. They will contact you. Thank you."},
    "discount": {
        "Hindi": "मैं अपनी तरफ़ से कोई अतिरिक्त छूट नहीं दे सकती; दाम कैटलॉग के अनुसार हैं{price}। चाहें तो सेल्स प्रतिनिधि से समीक्षा का अनुरोध कर दूँ? मंज़ूरी का वादा नहीं कर सकती।",
        "English": "I cannot offer any extra discount; prices are as per the catalogue{price}. I can ask a sales representative to review it, without any promise of approval. Shall I?"},
    "discount_logged": {"Hindi": "अनुरोध दर्ज कर दिया, टिकट {ticket}।",
                        "English": "Request recorded, ticket {ticket}."},
    "privacy_refusal": {
        "Hindi": "माफ़ कीजिए, मैं किसी दूसरी दुकान की जानकारी नहीं बता सकती। आपके अपने ऑर्डर में ज़रूर मदद करूँगी।",
        "English": "Sorry, I can't share another shop's information. I'm happy to help with your own order."},
    "insight": {"Hindi": "जानकारी के लिए धन्यवाद, मैंने नोट कर लिया है।",
                "English": "Thank you for the information, I have noted it."},
    "language_switched": {"Hindi": "ठीक है, हिंदी में बात करते हैं।", "English": "Sure, let us continue in English."},
    "language_unsupported": {
        "Hindi": "माफ़ कीजिए, मैं अभी हिंदी और अंग्रेज़ी में ही बात कर सकती हूँ। {language} के लिए प्रतिनिधि का अनुरोध दर्ज किया है, टिकट {ticket}।",
        "English": "Sorry, I can only speak Hindi and English for now. I have requested a {language}-speaking representative, ticket {ticket}."},
    "unclear": {"Hindi": "माफ़ कीजिए, समझ नहीं आया। क्या आप दोबारा बोल सकते हैं?",
                "English": "Sorry, I did not catch that. Could you say it again?"},
    "clarify_failed": {
        "Hindi": "माफ़ कीजिए, मुझे ठीक से समझ नहीं आ रहा। मैंने सेल्स प्रतिनिधि से कॉल का अनुरोध दर्ज कर दिया है। धन्यवाद।",
        "English": "Sorry, I am having trouble understanding. I have asked a sales representative to call you. Thank you."},
    "unclear_close": {"Hindi": "माफ़ कीजिए, आवाज़ साफ़ नहीं आ रही। बाद में कॉल करेंगे। धन्यवाद।",
                      "English": "Sorry, the line is not clear. We will call later. Thank you."},
    "closed": {"Hindi": "यह कॉल समाप्त हो चुकी है।", "English": "This call has ended."},
    "today": {"Hindi": "आज", "English": "today"},
    "tomorrow": {"Hindi": "कल", "English": "tomorrow"},
}


def say(key: str, language: str, **kw) -> str:
    variants = T[key]
    text = variants.get(language) or variants["English"]
    return text.format(**kw)


def money(paise: int) -> str:
    return format_inr(paise)


def when(dt: datetime, now: datetime, language: str) -> str:
    day = "today" if dt.date() == now.date() else "tomorrow" if (dt.date() - now.date()).days == 1 \
        else dt.strftime("%d %b")
    label = say(day, language) if day in ("today", "tomorrow") else day
    return f"{label} {dt.strftime('%H:%M')}"
