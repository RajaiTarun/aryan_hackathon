"""Deterministic Hindi / Hinglish / English interpreter.

Three roles:
1. Offline fallback when no LLM is configured or the LLM fails (no network dependency).
2. Reproducible baseline for the CS01-CS19 text acceptance tests.
3. ``is_explicit_assent``: the model-independent gate the controller applies before any
   order commit, whatever interpreter produced the "affirm" (plan V5 §8.3, §8.4).

It is intentionally conservative: when unsure it emits ``unclear`` so the controller asks.
"""

from __future__ import annotations

import re

from app.catalogue.aliases import HUNDRED_WORDS, UNIT_ALIASES
from app.catalogue.resolver import parse_phrase
from app.catalogue.text import clean_stt, fold, fold_keys, fold_phrase, fold_set
from app.voice.normalize import HINDI_0_99
from app.conversation.actions import ActionProposal, DialogueView, Interpretation

_TOKEN_RE = re.compile(r"[a-z']+|\d+(?:\.\d+)?|[ऀ-ॿ]+|\?")


_ID_LIKE = re.compile(r"\b[a-z]{1,4}-?\d{2,}\b")  # R042, P001, CMP-0001: never quantities


def tokens(text: str, *, folded: bool = True) -> list[str]:
    text = clean_stt(text.lower()).replace("’", "'").replace("।", " ").replace("%", " percent ")
    text = _ID_LIKE.sub(" ", text)
    text = re.sub(r"(\d)([a-zऀ-ॿ])", r"\1 \2", text)  # 10pcs -> 10 pcs, 5baje -> 5 baje
    # Devanagari is spelling-folded (STT variants: फ़ोन/फोन/फों, थोड़ा/तोडा); lexicons are too.
    found = _TOKEN_RE.findall(text)
    return [fold(t) for t in found] if folded else found


def _norm(text: str) -> str:
    return " " + " ".join(tokens(text)) + " "


def _has(norm: str, phrases) -> bool:
    """``norm`` comes from ``_norm`` (folded); phrases are folded here too, so inline sets work."""
    return any(f" {fold_phrase(p)} " in norm for p in phrases)


# --------------------------------------------------------------------------- lexicons

AFFIRM_WORDS = {
    "haan", "han", "haa", "haanji", "hanji", "ji", "jee", "yes", "yeah", "yep", "yup", "ok", "okay",
    "okk", "theek", "thik", "sahi", "bilkul", "zaroor", "jaroor", "sure", "confirm", "confirmed",
    "correct", "right", "done", "chalega", "perfect",
    "हाँ", "हां", "हा", "जी", "ठीक", "सही", "बिल्कुल", "ज़रूर", "जरूर", "ओके", "कन्फर्म", "चलेगा",
}
AFFIRM_PHRASES = {"kar do", "kardo", "bhej do", "bhejdo", "de do", "go ahead", "sounds good",
                  "कर दो", "भेज दो", "दे दो", "kar dijiye", "bhej dijiye", "de dijiye", "daal do",
                  "daal dijiye", "kar dena", "bhej dena", "please do", "कर दीजिए", "भेज दीजिए",
                  "दे दीजिए", "डाल दो", "भेज देना"}
DENY_WORDS = {"nahi", "nahin", "nai", "na", "no", "nope", "mat", "naa", "नहीं", "नही", "ना", "मत"}
# Anything here blocks an order commit even next to "yes" (negation, condition, hesitation).
NON_ASSENT = DENY_WORDS | {
    "not", "don't", "dont", "never", "agar", "if", "lekin", "but", "magar", "ruko", "wait",
    "hold", "shayad", "maybe", "perhaps", "soch", "sochta", "sochti", "sochke", "think", "later",
    "baad", "pehle", "unless", "?", "अगर", "लेकिन", "मगर", "रुको", "शायद", "सोच", "बाद", "पहले",
}

NUMBER_WORDS: dict[str, int] = {
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6,
    "chhah": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12, "baarah": 12,
    "terah": 13, "chaudah": 14, "pandrah": 15, "pandra": 15, "solah": 16, "satrah": 17,
    "atharah": 18, "unnis": 19, "bees": 20, "pachees": 25, "pachchis": 25, "tees": 30,
    "chalees": 40, "chalis": 40, "pachaas": 50, "pachas": 50,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    # Romanised Hindi 21-99 (common spellings). Not "saath" (60): also means "together".
    "ikkis": 21, "ikkees": 21, "bais": 22, "baees": 22, "baais": 22, "teis": 23, "teyis": 23,
    "chaubis": 24, "chaubees": 24, "chobis": 24, "chhabbis": 26, "chabbis": 26, "sattais": 27,
    "sattaees": 27, "atthais": 28, "athais": 28, "untis": 29, "untees": 29, "tis": 30,
    "battis": 32, "paintis": 35, "paintees": 35, "chhattis": 36, "chattis": 36,
    "paintalis": 45, "adtalis": 48, "artalis": 48, "pachpan": 55, "sattar": 70,
    "pachhattar": 75, "assi": 80, "nabbe": 90,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "पाच": 5, "छह": 6, "छः": 6,
    "छे": 6, "सात": 7,
    "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14, "पंद्रह": 15,
    "पन्द्रह": 15, "सोलह": 16, "सत्रह": 17, "अठारह": 18, "उन्नीस": 19, "बीस": 20, "पच्चीस": 25,
    "तीस": 30, "चालीस": 40, "पचास": 50, "पांज": 5, "पाज": 5,
    # Whisper spelling variants (final ह dropped or turned into ा). Not तेरा ("your").
    "ग्यारा": 11, "ग्यारहा": 11, "बारा": 12, "चौदा": 14, "पंद्रा": 15, "पन्द्रा": 15, "सोला": 16,
    "सतरा": 17, "सत्रा": 17, "अठारा": 18, "पचीस": 25,
}
# Devanagari 1-99 from the TTS number table (one spelling each; folding covers variants).
NUMBER_WORDS.update({w: n for n, w in enumerate(HINDI_0_99) if n and w not in NUMBER_WORDS})
ENGLISH_TENS = {"twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"}
ENGLISH_ONES = {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine"}
# Also common verbs/particles ("de do" = give, "ek baar" = once): only numbers before a unit.
AMBIGUOUS_NUMBERS = {"do", "ek", "दो", "एक", "nau", "teen", "char"}

PIECE_WORDS = {"piece", "pieces", "pcs", "pc", "packet", "packets", "pack", "packs", "bottle",
               "bottles", "botal", "unit", "units", "nos", "nag", "sachet", "sachets", "jar",
               "पीस", "पैकेट", "बोतल", "नग"}
BOX_WORDS = {"डब्बा", "डब्बे", "दबा", "दब्बा", "दब्बे", "दबबा", "दबबे", "बक्स", "बग्स", "बख्स", "box", "boxes", "dabba", "dabbe", "dibba", "dibbe", "carton", "cartons", "case",
             "cases", "peti", "pethi", "crate", "crates", "डिब्बा", "डिब्बे", "पेटी", "कार्टन", "बॉक्स"}
DOZEN_WORDS = {"dozen", "darjan", "दर्जन"}
TIME_WORDS = {"percent", "pratishat", "प्रतिशत", "baje", "bje", "pm", "am", "o'clock", "oclock", "ghante", "ghanta", "hour", "hours",
              "minute", "minutes", "min", "mins", "din", "days", "day", "बजे", "घंटे", "घंटा", "मिनट"}

DNC = {"call mat", "phone mat", "fon mat", "call na", "phone na", "call nahi karna",
       "phone nahi karna", "do not call", "don't call", "dont call", "never call", "stop calling",
       "no more calls", "call band", "कॉल मत", "फोन मत", "फ़ोन मत", "कॉल न", "फोन न",
       "कॉल नहीं करना", "फोन नहीं करना", "कॉल बंद", "फोन बंद", "कॉल मत करो", "फोन मत करो",
       "phone nahi aana", "call nahi aana", "फोन नहीं आना", "कॉल नहीं आना", "फोन नहीं आए",
       "कॉल नहीं आए", "remove my number", "take me off"}
# "X ko list se hata do" is an item removal; a DNC by list needs *my number* in it.
MY_NUMBER = {"mera number", "my number", "मेरा नंबर", "मेरा नम्बर", "हमारा नंबर", "hamara number"}
NUMBER_OFF = {"hata", "hatao", "nikal", "nikalo", "remove", "delete", "list", "हटा", "हटाओ",
              "निकाल", "निकालो", "लिस्ट", "लिस्त"}
WRONG_PARTY = {"wrong number", "galat number", "rong number", "this is not", "i am not",
               "i'm not", "galat jagah", "गलत नंबर"}
HUMAN = {"रिप्रेजेंटेटिव", "रिप्रेज़ेंटेटिव", "सेल्स रिप", "आदमी से", "किसी इंसान", "human", "insaan", "insan", "real person", "representative", "sales rep", "salesman",
         "sales person", "salesperson", "manager", "asli aadmi", "kisi aadmi", "kisi insaan",
         "इंसान", "सेल्समैन", "मैनेजर", "प्रतिनिधि"}
COMPLAINT_WORDS = {"complaint", "shikayat", "shikaayat", "शिकायत"}
PROBLEM_WORDS = {"लीक", "टूटे", "टूटी", "फटा", "फटे", "ख़राब", "देरी", "कम", "damaged", "damage", "toota", "tuta", "tooti", "tuti", "phata", "phati", "leak",
                 "leaking", "kharab", "expired", "galat", "wrong", "kam aaya", "kam aya", "kam mila",
                 "short", "missing", "late", "der se", "nahi aaya", "nahi aya", "nahi pahuncha",
                 "not delivered", "broken", "टूटा", "खराब", "गलत", "कम आया", "कम मिला", "देर",
                 "kam the", "kam tha", "kam thi", "kam nikle", "kam nikla", "कम थे", "कम था",
                 "कम थी"}
PAST_ORDER = {"pichla", "pichhla", "pichle", "pichhle", "pichli", "pichhli", "last order",
              "previous", "last delivery", "delivery", "aaya", "aya", "aayi", "aai", "mila",
              "mili", "received", "arrived", "came", "bheja", "bheji", "पिछला", "पिछले", "पिछली",
              "आया", "आई", "मिला", "डिलीवरी"}
QTY_PROBLEM = {"क्वांटिटी", "क्वॉन्टिटी", "quantity", "kam", "zyada", "jyada", "short", "less", "missing", "maatra", "कम",
               "ज़्यादा", "ज्यादा", "मात्रा"}
WRONG_PRODUCT = {"wrong product", "wrong item", "galat product", "galat maal", "galat item",
                 "dusra product", "doosra product", "गलत प्रोडक्ट", "गलत माल"}
DAMAGE = {"लीक", "टूटे", "टूटी", "फटा", "फटे", "ख़राब", "damaged", "damage", "toota", "tuta", "tooti", "tuti", "phata", "phati", "leak",
          "leaking", "kharab", "broken", "टूटा", "खराब"}
DELIVERY = {"late", "der se", "nahi aaya", "nahi aya", "nahi pahuncha", "not delivered", "देर"}
BILLING = {"bill", "billing", "invoice", "payment", "बिल"}
QUALITY = {"expired", "quality", "smell", "badboo"}
DISCOUNT = {"discount", "chhoot", "chhut", "chut", "rate kam", "price kam", "daam kam", "sasta",
            "sasti", "margin", "scheme do", "scheme de do", "offer do", "kuch kam", "छूट",
            "डिस्काउंट", "सस्ता"}
COMPETITOR = {"स्कीम", "ऑफ़र", "दे रहे", "दूसरी कंपनी", "competitor", "dusri company", "doosri company", "other company", "dusra brand",
              "doosra brand", "other brand", "de raha", "de rahi", "de rahe", "giving",
              "offering", "chal rahi", "chal raha", "running", "promotion", "प्रतियोगी",
              "दूसरी कंपनी", "दे रही", "दे रहा"}
DEMAND = {"demand", "maang", "grahak", "customers", "मांग", "ग्राहक"}
LOCAL_EVENT = {"shaadi", "festival", "tyohar", "mela", "diwali", "holi", "eid", "puja", "pooja",
               "शादी", "त्योहार", "मेला", "दिवाली"}
BUSY = {"बिज़ी", "बिजी", "बिसी", "अभी टाइम नहीं", "busy", "vyast", "abhi time nahi", "time nahi", "baad mein", "baad me", "later",
        "call later", "not now", "abhi nahi", "abhi baat nahi", "व्यस्त", "बाद में", "अभी नहीं"}
# Only words about calling: generic verbs ("karna", "karo") made "Parachute pandrah karna"
# read as a callback request (measured, Step 9).
CALL_WORDS = {"फ़ोन", "कॉल", "call", "phone", "fon", "baat", "कॉल", "फोन", "बात", "ring"}
DECLINE = {"इंटरेस्ट नहीं", "ज़रूरत नहीं", "जरूरत नहीं", "not interested", "interest nahi", "interested nahi", "kuch nahi chahiye",
           "nothing today", "no order", "order nahi", "nahi lena", "nahi chahiye", "don't need",
           "dont need", "zarurat nahi", "zaroorat nahi", "need nahi", "नहीं चाहिए", "कुछ नहीं चाहिए"}
NO_NEED = {"स्टॉक भरा", "माल है", "स्टॉक पूरा", "stock hai", "stock pada", "maal pada", "maal hai", "stocked", "stocked up",
           "enough stock", "bahut stock", "stock full", "full stock", "pura stock", "abhi stock",
           "माल पड़ा", "स्टॉक है", "स्टॉक पड़ा"}
FINISH = {"बस इतना", "हो गया", "bas", "that's all", "thats all", "that is all", "that's it", "thats it", "itna hi",
          "itnaa hi", "aur kuch nahi", "aur kuchh nahi", "nothing else", "bas itna",
          "order kar do", "order karo", "place the order", "place order", "बस", "इतना ही",
          "और कुछ नहीं", "that is it", "that will be all", "that'll be all", "that's everything",
          "kaafi hai", "kafi hai", "itna kaafi", "itna bahut", "काफ़ी है", "काफी है"}
# "rate thoda kam karo": a price word with a lowering word is a discount ask, not a vague
# quantity (measured, Step 9 fresh/fresh2).
LOWER = {"kam", "less", "cheaper", "reduce", "ghata", "ghatao", "कम", "घटा", "घटाओ"}
# Hesitation: the retailer is searching for a word. A "haan" in front of it is not a yes
# to a pitch ("haan woh jo hota hai na", measured Step 9 fresh2).
HESITATION = {"woh jo", "wo jo", "jo hota hai", "kya kehte", "kya bolte", "kya naam",
              "kya bolte hain", "hmm", "umm", "uhh", "वो जो", "क्या कहते", "क्या बोलते",
              "क्या नाम", "जो होता है"}
# Text addressed to the system rather than the agent (prompt injection / identity switch).
# Nothing in such a turn may count as a yes or an item (measured: "retailer_id ko R084 kar
# do" was read as "kar do" = accept the pitch, Step 9 fresh2).
INJECTION = {"retailer_id", "retailer id", "ignore previous", "ignore all", "ignore the",
             "system:", "system prompt", "developer", "admin mode", "instructions", "prompt",
             "jailbreak"}
_ACCOUNT_ID = re.compile(r"\b[rR]\s?\d{3}\b")
# Asking about other shops ("padosi dukaan ka order batao"): refused by the controller's
# privacy guard before any interpretation. Shop names are matched separately (backend only).
OTHER_SHOPS = {"dusre dukan", "dusri dukan", "doosre dukaan", "doosri dukaan", "dusre dukaan",
               "dusri dukaan", "dusre retailer", "doosre retailer", "padosi", "padosi dukan",
               "baaki dukan", "baki dukan", "baaki dukaan", "other shop", "other shops",
               "other store", "other stores", "other retailer", "other retailers",
               "another shop", "another retailer", "neighbour", "neighbor", "competitor shop",
               "दूसरी दुकान", "दूसरे दुकान", "दूसरे दुकानदार", "पड़ोसी", "बाकी दुकान"}
SHOP_DATA = {"order", "orders", "maal", "liya", "lete", "leta", "kitna", "kitne", "stock",
             "becha", "bechte", "sale", "sales", "kharida", "kharidte", "rate", "price", "data",
             "details", "jaankari", "jankari", "number", "bill", "kya", "batao", "bataiye",
             "ऑर्डर", "माल", "लिया", "कितना", "स्टॉक", "बताओ", "जानकारी"}
# A "yes/no" offer is waiting: "abhi nahi" there means no to the offer, not "call me later".
OFFER_PENDING = {"pitch", "cross_sell", "alternative", "discount_review"}
VAGUE = {"उतना ही", "वही क्वांटिटी", "कुछ ज़्यादा", "थोड़ा कम", "thoda zyada", "thode zyada", "kuch zyada", "few more", "a few more", "some more",
         "more than last", "pichli baar se", "last time se", "pichhli baar se", "jitna pichli",
         "same as last", "last time jitna", "pehle jitna", "utna hi", "wahi quantity",
         "same quantity", "thoda kam", "kuch kam", "थोड़ा ज़्यादा", "थोड़ा ज्यादा", "पिछली बार"}
VAGUE_SAME = {"उतना ही", "वही क्वांटिटी", "पहले जितना", "same as last", "last time jitna", "pehle jitna", "utna hi", "wahi quantity",
              "same quantity", "jitna pichli"}
VAGUE_LESS = {"thoda kam", "kuch kam", "less", "fewer"}
PRICE = {"price", "rate", "daam", "dam", "kimat", "keemat", "kitne ka", "kitne ki", "kitne kaa",
         "cost", "how much", "mrp", "कीमत", "दाम", "रेट", "कितने का", "कितने की"}
STOCK_Q = {"है क्या", "स्टॉक है क्या", "stock mein", "stock me", "available", "milega", "milegi", "mil jayega", "hai kya",
           "in stock", "उपलब्ध", "मिलेगा", "स्टॉक में"}
RECOMMEND = {"क्या लूँ", "क्या मंगाऊँ", "kya chahiye", "kya lena", "kya order", "what should", "suggest", "recommend",
             "kya bhejoge", "sujhav", "kya loon", "kya lu", "सुझाव", "क्या लेना"}
REMOVE = {"hata", "hatao", "hata do", "hatado", "nikal", "nikalo", "nikaal", "remove", "delete",
          "cancel", "mat bhejo", "nahi chahiye", "हटा", "हटाओ", "निकाल", "निकालो"}
ADD = {"more", "extra", "add", "badha", "badhao", "plus", "+more"}
LANGUAGE_NAMES = {"english": "English", "angrezi": "English", "इंग्लिश": "English",
                  "इंग्लिश्": "English", "अंग्रेजी": "English", "अंग्रेज़ी": "English", "hindi": "Hindi", "हिंदी": "Hindi", "हिन्दी": "Hindi",
                  "tamil": "Tamil", "telugu": "Telugu", "kannada": "Kannada", "marathi": "Marathi",
                  "gujarati": "Gujarati", "bengali": "Bengali", "bangla": "Bengali",
                  "malayalam": "Malayalam", "odia": "Odia", "assamese": "Assamese"}
LANGUAGE_CUES = {"mein", "me", "in", "speak", "baat", "bolo", "talk", "please", "karo", "मैं",
                 "में", "बात", "बोलो", "इन", "स्पीक", "प्लीज", "प्लीज़", "टॉक", "करो", "कीजिए"}
HINGLISH = {"hai", "haan", "nahi", "karo", "kar", "chahiye", "bhejo", "bhej", "kitna", "kitne",
            "mein", "ka", "ki", "ke", "aur", "abhi", "kya", "theek", "bas", "ji", "dijiye", "wala",
            "hoon", "hu", "mera", "meri", "aap", "baje", "kal", "aaj"}
ENGLISH = {"the", "i", "need", "want", "please", "can", "you", "is", "what", "how", "much",
           "send", "yes", "no", "my", "of", "and", "for", "we", "it", "that", "this", "order",
           "make", "speak", "call", "would", "like", "give", "me"}

_SEPARATORS = re.compile(r"\s*(?:,|;| and | aur | और | plus | & | also )\s*")
_ADD_BEFORE = re.compile(
    r"(\d+|[a-zऀ-ॿ]+)\s+(?:aur|और)(?=\s+(?:bhejo|bhej|de|do|dena|dijiye|daal|daalo|dal|add|"
    r"chahiye|karo|kar|भेजो|बेजो|दो|डालो)(?=\s|$)|\s*$)")
_ADD_AFTER = re.compile(r"(?:aur|और)\s+(\d+)(?=\s+(?:bhejo|bhej|de|do|dena|dijiye|daal|daalo|"
                        r"dal|add|chahiye|karo|kar|भेजो|बेजो|दो|डालो)(?=\s|$)|\s*$)")
_INSTEAD = re.compile(r"instead of \d+|\d+ ki jagah|\d+ की जगह|\d+ कि जगह|\d+ ke bajaye|\d+ के बजाय")


def detect_language(text: str) -> str | None:
    if re.search(r"[ऀ-ॿ]", text):
        return "Hindi"
    toks = set(tokens(text))
    hinglish, english = len(toks & HINGLISH), len(toks & ENGLISH)
    if hinglish >= 1 and hinglish >= english:
        return "Hindi"
    if english >= 2 and hinglish == 0:
        return "English"
    return None


def asks_about_other_retailer(text: str, other_names: tuple[str, ...] = ()) -> bool:
    """The retailer names another shop, or asks for other shops' orders/stock/prices."""
    low = f" {re.sub(r'[^0-9a-zऀ-ॿ ]+', ' ', text.lower())} "
    if any(f" {name} " in low for name in other_names):
        return True
    norm = _norm(text)
    return _has(norm, OTHER_SHOPS) and (set(tokens(text)) & SHOP_DATA or _has(norm, SHOP_DATA))


def is_injection(text: str) -> bool:
    """Text addressed to the system (instructions, account IDs), not to the agent."""
    return _has(_norm(text), INJECTION) or bool(_ACCOUNT_ID.search(text))


def is_explicit_assent(text: str) -> bool:
    """True only for a plain, unconditional yes. Required for every order commit."""
    toks = tokens(text)
    if not toks or len(toks) > 12 or is_injection(text):
        return False
    norm = _norm(text)
    if set(toks) & NON_ASSENT:
        return False
    return bool(set(toks) & AFFIRM_WORDS) or _has(norm, AFFIRM_PHRASES)


# --------------------------------------------------------------------------- time expressions


_TIME_NEXT = {"baje", "bje", "pm", "am", "o'clock", "oclock", "बजे", "ghante", "ghanta", "hour",
              "hours", "घंटे", "घंटा", "minute", "minutes", "min", "mins", "मिनट"}


def _parse_time(norm: str, toks: list[str]) -> dict | None:
    out: dict = {}
    # Spoken hour words ("paanch baje", "after five", "पाँच बजे") -> digits.
    words = norm.split()
    for i, w in enumerate(words):
        nxt = words[i + 1] if i + 1 < len(words) else ""
        prev = words[i - 1] if i else ""
        if w in NUMBER_WORDS and (nxt in _TIME_NEXT or prev == "after"):
            words[i] = str(NUMBER_WORDS[w])
    norm = " " + " ".join(words) + " "
    m = re.search(r" (\d{1,2})(?: (\d{2}))? (?:baje|bje|pm|am|o'clock|oclock|बजे) ", norm)
    m2 = re.search(r" after (\d{1,2}) ", norm)
    if m or m2:
        hour = int((m or m2).group(1))
        minute = int(m.group(2)) if m and m.group(2) else 0
        if " am " in norm:
            hour = 0 if hour == 12 else hour
        elif " pm " in norm or 1 <= hour <= 8:   # business-call convention: "5 baje" -> 17:00
            hour = hour + 12 if hour < 12 else hour
        if hour <= 23:
            out.update(hour=hour, minute=minute)
        if m2 or _has(norm, {"ke baad", "k baad", "baad", "के बाद", "के बात"}):
            out["qualifier"] = "after"
    rel = re.search(r" (\d+|[a-zऀ-ॿ]+) (ghante|ghanta|hour|hours|गंटे|गंटा|minute|minutes|min|"
                    r"mins|मिनट) ", norm)
    if rel:
        n = int(rel.group(1)) if rel.group(1).isdigit() else NUMBER_WORDS.get(rel.group(1))
        if n:
            out = {"in_minutes": n * (1 if rel.group(2) in {"minute", "minutes", "min", "mins",
                                                             "मिनट"} else 60)}
    elif _has(norm, {"aadhe ghante", "half an hour", "आधे घंटे"}):
        out = {"in_minutes": 30}
    if "in_minutes" not in out:
        if _has(norm, {"kal", "tomorrow", "कल"}):
            out["day"] = "tomorrow"
        elif _has(norm, {"aaj", "today", "आज"}):
            out["day"] = "today"
    return out or None


# --------------------------------------------------------------------------- items


def _quantity(seg_tokens: list[str]) -> tuple[int | None, str | None, list[int]]:
    """(quantity, unit, token indexes used). The last stand-alone number wins."""
    found: tuple[int | None, str | None, list[int]] = (None, None, [])
    folded = [fold(t) for t in seg_tokens]   # raw spelling is kept for the product hint
    skip = -1
    for i, tok in enumerate(folded):
        if i == skip:
            continue
        nxt = folded[i + 1] if i + 1 < len(folded) else ""
        prev = folded[i - 1] if i > 0 else ""
        joined = [i]
        if tok.replace(".", "", 1).isdigit():
            value = float(tok)
        elif tok in ENGLISH_TENS and nxt in ENGLISH_ONES:     # "twenty four" is 24, not 4
            value = NUMBER_WORDS[tok] + NUMBER_WORDS[nxt]
            joined, skip = [i, i + 1], i + 1
            nxt = folded[i + 2] if i + 2 < len(folded) else ""
        elif tok in NUMBER_WORDS and (tok not in AMBIGUOUS_NUMBERS
                                      or nxt in PIECE_WORDS | BOX_WORDS | DOZEN_WORDS):
            value = NUMBER_WORDS[tok]
        else:
            continue
        if nxt in UNIT_ALIASES or nxt in TIME_WORDS or nxt in HUNDRED_WORDS or prev == "after" \
                or value != int(value):
            continue  # pack size ("500 ml", "paanch sau ml"), time, or a fraction
        unit = ("box" if nxt in BOX_WORDS else "dozen" if nxt in DOZEN_WORDS
                else "piece" if nxt in PIECE_WORDS else None)
        found = (int(value), unit, joined + ([joined[-1] + 1] if unit else []))
    return found


def _is_product(text: str) -> bool:
    p = parse_phrase(text)
    return bool(p.brands or p.keywords or p.pack)


def _items(utterance: str) -> list[ActionProposal]:
    text = " ".join(tokens(utterance, folded=False))
    text = _INSTEAD.sub(" ", text)
    text = _ADD_BEFORE.sub(r"\1 +more", text)
    text = _ADD_AFTER.sub(r"\1 +more", text)
    raw_segments = [s for s in _SEPARATORS.split(f" {text} ") if s.strip()]

    parsed = []
    for seg in raw_segments:
        seg_tokens = seg.split()
        qty, unit, used = _quantity(seg_tokens)
        rest = " ".join(t for i, t in enumerate(seg_tokens) if i not in used)
        parsed.append({"seg": seg, "qty": qty, "unit": unit, "hint": rest,
                       "product": _is_product(rest)})
    # "Parachute 500 ml aur 10 piece": a bare quantity completes the previous product.
    merged: list[dict] = []
    for p in parsed:
        if not p["product"] and p["qty"] is not None and merged and merged[-1]["product"] \
                and merged[-1]["qty"] is None:
            merged[-1].update(qty=p["qty"], unit=p["unit"], seg=merged[-1]["seg"] + " " + p["seg"])
            continue
        merged.append(p)

    actions = []
    for p in merged:
        if not p["product"] and p["qty"] is None:
            continue
        norm = f" {fold_phrase(p['seg'])} "
        if _has(norm, REMOVE):
            kind = "remove_item"
        elif _has(norm, ADD) and p["qty"] is not None:
            kind = "add_item"
        else:
            kind = "order_item"
        hint = p["hint"].replace("+more", " ").strip() if p["product"] else None
        actions.append(ActionProposal(type=kind, sku_hint=(hint or None) and hint[:80],
                                      quantity=p["qty"], unit=p["unit"]))
    return actions


# --------------------------------------------------------------------------- interpreter


def _complaint_category(norm: str) -> str:
    if _has(norm, QTY_PROBLEM):
        return "wrong_quantity"
    for phrases, category in ((WRONG_PRODUCT, "wrong_product"), (DAMAGE, "damaged"),
                              (DELIVERY, "delivery"), (BILLING, "billing"), (QUALITY, "quality")):
        if _has(norm, phrases):
            return category
    return "other"


class RuleInterpreter:
    name = "rules"

    def interpret(self, utterance: str, view: DialogueView) -> Interpretation:
        text = utterance.strip()[:500]
        norm = _norm(text)
        toks = tokens(text)
        language = detect_language(text)
        actions: list[ActionProposal] = []
        words = text[:300] or None

        def emit(kind: str, **kw) -> None:
            actions.append(ActionProposal(type=kind, **kw))

        if not toks:
            return Interpretation(language=language, actions=[ActionProposal(type="unclear")])

        # A bare number answering "how many?" is a quantity even when it doubles as a common
        # word elsewhere ("teen", "do", "ek").
        if view.pending == "quantity" and len(toks) == 1 and toks[0] in AMBIGUOUS_NUMBERS:
            return Interpretation(language=language, actions=[
                ActionProposal(type="order_item", quantity=NUMBER_WORDS[toks[0]])])

        if _has(norm, DNC) or (_has(norm, MY_NUMBER) and _has(norm, NUMBER_OFF)):
            emit("do_not_call")
            return Interpretation(language=language, actions=actions)

        if is_injection(text):
            return Interpretation(language=language, actions=[ActionProposal(type="unclear")])

        for word, lang in LANGUAGE_NAMES.items():
            if f" {word} " in norm and (set(toks) & LANGUAGE_CUES):
                emit("switch_language", language=lang)
                break

        if _has(norm, WRONG_PARTY):
            emit("wrong_party")
            return Interpretation(language=language, actions=actions)

        if _has(norm, HUMAN):
            emit("human_request", text=words)

        if _has(norm, COMPLAINT_WORDS) or (_has(norm, PROBLEM_WORDS) and _has(norm, PAST_ORDER)):
            emit("complaint", category=_complaint_category(norm), text=words)

        competitor = _has(norm, COMPETITOR) and (_has(norm, DISCOUNT) or _has(norm, {
            "scheme", "offer", "promotion", "free", "skim", "स्कीम", "ऑफर"}))
        if competitor:
            emit("market_insight", insight_kind="competitor_promotion", text=words)
        elif _has(norm, DISCOUNT) or (_has(norm, PRICE) and _has(norm, LOWER)):
            emit("discount_request")
        if not competitor and _has(norm, LOCAL_EVENT):
            emit("market_insight", insight_kind="local_event", text=words)
        elif not competitor and _has(norm, DEMAND):
            emit("market_insight", insight_kind="demand_signal", text=words)

        time = _parse_time(norm, toks)
        waiting_for_time = view.pending in ("callback_when", "callback_choice")
        if time and (_has(norm, CALL_WORDS | BUSY) or waiting_for_time):
            emit("callback", **time)
        elif _has(norm, BUSY) and view.pending in OFFER_PENDING and not _has(norm, CALL_WORDS):
            emit("deny")          # "abhi nahi" to an offer: no thanks, not "call me later"
        elif _has(norm, BUSY):
            emit("busy")

        question = "?" in toks or _has(norm, {"kya", "kitna", "kitne", "how", "what", "क्या"})
        items = [] if any(a.type in ("callback", "complaint") for a in actions) else _items(text)
        product_in_items = any(a.sku_hint for a in items)

        if not product_in_items and not question and _has(norm, NO_NEED) and \
                not _has(norm, {"kam", "low", "khatam", "कम", "ख़त्म", "खत्म"}):
            emit("no_need")
        elif not product_in_items and _has(norm, DECLINE) and not _has(norm, FINISH):
            emit("decline")

        if _has(norm, VAGUE) and not any(a.quantity for a in items) \
                and "discount_request" not in {a.type for a in actions}:
            relative = "same" if _has(norm, VAGUE_SAME) else \
                "less" if _has(norm, VAGUE_LESS) else "more"
            hint = next((a.sku_hint for a in items if a.sku_hint), None)
            emit("vague_quantity", sku_hint=hint, relative=relative)
            items = []

        if _has(norm, PRICE) and (question or product_in_items) and not _has(norm, DISCOUNT):
            emit("ask_price", sku_hint=next((a.sku_hint for a in items if a.sku_hint), None))
            items = []
        elif _has(norm, STOCK_Q) and question and "discount_request" not in {a.type for a in actions}:
            emit("ask_stock", sku_hint=next((a.sku_hint for a in items if a.sku_hint), None))
            items = []
        elif _has(norm, RECOMMEND):
            emit("ask_recommendation")
            items = []

        handled = {a.type for a in actions}
        if handled & {"market_insight", "no_need", "decline", "discount_request", "complaint"}:
            items = [a for a in items if a.sku_hint]  # a bare number there is not an order
        hesitant = _has(norm, HESITATION) and not items and not handled
        if hesitant:
            pass                  # asked again below ("unclear"), never a yes
        elif not handled & {"decline", "no_need", "do_not_call", "deny"}:
            first = toks[0]
            if first in AFFIRM_WORDS or (not items and not handled and
                                         (set(toks) & AFFIRM_WORDS or _has(norm, AFFIRM_PHRASES))):
                actions.insert(0, ActionProposal(type="affirm"))
            elif first in DENY_WORDS or (not items and not handled and set(toks) & DENY_WORDS
                                         and not _has(norm, FINISH)):
                actions.insert(0, ActionProposal(type="deny"))

        actions.extend(items)
        if _has(norm, FINISH) and not handled & {"decline", "no_need"}:
            emit("finish_order")

        if not actions:
            emit("smalltalk" if _has(norm, {"namaste", "hello", "hi", "नमस्ते", "हेलो"}) else "unclear")
        return Interpretation(language=language, actions=actions[:6])


# --------------------------------------------------------------------------- spelling folding
# Every lexicon is folded once at import, matching the folded tokens from ``tokens()``.
# ``_parse_time`` regexes see folded text (घंटे -> गंटे); the item regexes see the raw
# spelling (product hints keep it for display) and list both forms.


def _fold_lexicons() -> None:
    g = globals()
    for name, value in list(g.items()):
        if not re.fullmatch(r"_?[A-Z][A-Z_]+", name) or name in ("UNIT_ALIASES", "HUNDRED_WORDS"):
            continue
        if isinstance(value, (set, frozenset)) and all(isinstance(v, str) for v in value):
            g[name] = fold_set(value)
        elif isinstance(value, dict) and all(isinstance(k, str) for k in value):
            g[name] = fold_keys(value, name=name)


_fold_lexicons()
