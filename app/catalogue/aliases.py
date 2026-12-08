"""Spoken-form aliases for the catalogue (English, Hinglish and common Devanagari STT output).

Aliases map to canonical tokens; they never map directly to a SKU. Resolution and
ambiguity handling live in ``resolver.py``. Extend these tables from observed STT errors.
"""

from __future__ import annotations

from app.catalogue.text import fold_keys, fold_set

# Phrase -> canonical token. Multi-word phrases are matched before single words.
BRAND_ALIASES: dict[str, str] = {
    "parachute": "Parachute", "parashoot": "Parachute", "parachoot": "Parachute",
    "parashut": "Parachute", "पैराशूट": "Parachute", "पेराशूट": "Parachute", "पैराशुट": "Parachute",
    "saffola": "Saffola", "safola": "Saffola", "saffolla": "Saffola", "safoula": "Saffola",
    "सफोला": "Saffola", "सफ़ोला": "Saffola", "सफ़ोल": "Saffola",
    "livon": "Livon", "leevon": "Livon", "लिवॉन": "Livon", "लिवन": "Livon", "लिवोन": "Livon", "लीवॉन": "Livon",
    "set wet": "Set Wet", "setwet": "Set Wet", "सेट वेट": "Set Wet", "सेटवेट": "Set Wet", "सेट वेड": "Set Wet",
    "nihar": "Nihar", "niharr": "Nihar", "निहार": "Nihar",
}

KEYWORD_ALIASES: dict[str, str] = {
    "advanced": "advansed", "advansed": "advansed", "एडवांस्ड": "advansed",
    "jasmine": "jasmine", "chameli": "jasmine", "चमेली": "jasmine", "जैस्मिन": "jasmine",
    "aloe vera": "aloe", "aloevera": "aloe", "aloe": "aloe", "एलोवेरा": "aloe", "एलो वेरा": "aloe",
    "coconut": "coconut", "nariyal": "coconut", "नारियल": "coconut", "कोकोनट": "coconut",
    "कोकोनट्": "coconut", "कोकनट": "coconut", "कोकुनट": "coconut", "कोकोनेट": "coconut",
    "oil": "oil", "tel": "oil", "तेल": "oil", "ऑयल": "oil", "आयल": "oil", "अयल": "oil",
    "ऑइल": "oil", "आइल": "oil",
    "gold": "gold", "गोल्ड": "gold", "गुल्ड": "gold", "गुल्ट": "gold", "गोल्ट": "gold",
    "active": "active", "एक्टिव": "active",
    "oats": "oats", "ओट्स": "oats", "जई": "oats",
    "masala": "masala", "मसाला": "masala",
    "serum": "serum", "सीरम": "serum",
    "hair gel": "gel", "gel": "gel", "जेल": "gel",
    "deodorant": "deodorant", "deo": "deodorant", "body spray": "deodorant", "spray": "deodorant",
    "डियो": "deodorant", "दियो": "deodorant", "डीओ": "deodorant", "डिओडोरेंट": "deodorant",
    "hair cream": "cream", "cream": "cream", "क्रीम": "cream",
    "hair": "hair", "बाल": "hair", "हेयर": "hair", "हैर": "hair",
    "naturals": "naturals", "natural": "naturals", "नेचुरल्स": "naturals",
    "honey": "honey", "shahad": "honey", "शहद": "honey", "हनी": "honey",
    "peanut butter": "peanut", "peanut": "peanut", "butter": "butter", "मूंगफली": "peanut",
}

# Keywords that identify each product line. Generic words (oil, hair, coconut) score lower
# implicitly because they are shared by several lines.
PRODUCT_KEYWORDS: dict[str, set[str]] = {
    "Parachute Coconut Oil": {"coconut", "oil"},
    "Parachute Advansed Jasmine": {"advansed", "jasmine"},
    "Parachute Advansed Aloe Vera": {"advansed", "aloe"},
    "Saffola Gold": {"gold", "oil"},
    "Saffola Active": {"active", "oil"},
    "Saffola Oats": {"oats"},
    "Saffola Masala Oats": {"masala", "oats"},
    "Livon Serum": {"serum", "hair"},
    "Set Wet Hair Gel": {"gel", "hair"},
    "Set Wet Deodorant": {"deodorant"},
    "Parachute Hair Cream": {"cream", "hair"},
    "Nihar Naturals Coconut Oil": {"naturals", "coconut", "oil"},
    "Saffola Honey": {"honey"},
    "Saffola Peanut Butter": {"peanut", "butter"},
}

# When only the brand is spoken, assume its core line but still clarify the pack.
CORE_LINE: dict[str, str] = {
    "Parachute": "Parachute Coconut Oil",
    "Nihar": "Nihar Naturals Coconut Oil",
    "Livon": "Livon Serum",
}

UNIT_ALIASES: dict[str, str] = {
    "ml": "ml", "mls": "ml", "milliliter": "ml", "millilitre": "ml", "एमएल": "ml", "मिली": "ml",
    "l": "l", "ltr": "l", "litre": "l", "liter": "l", "litres": "l", "liters": "l",
    "लीटर": "l", "लिटर": "l",
    "g": "g", "gm": "g", "gms": "g", "gram": "g", "grams": "g", "ग्राम": "g",
    "kg": "kg", "kgs": "kg", "kilo": "kg", "किलो": "kg",
}

NUMBER_WORDS: dict[str, float] = {
    "ek": 1, "one": 1, "एक": 1,
    "do": 2, "two": 2, "दो": 2,
    "teen": 3, "three": 3, "तीन": 3,
    "char": 4, "chaar": 4, "four": 4, "चार": 4,
    "paanch": 5, "panch": 5, "five": 5, "पांच": 5, "पाँच": 5, "पाच": 5, "पांज": 5, "पाज": 5,
    "das": 10, "ten": 10, "दस": 10,
    "aadha": 0.5, "adha": 0.5, "half": 0.5, "आधा": 0.5,
    "dedh": 1.5, "डेढ़": 1.5,
    "dhai": 2.5, "ढाई": 2.5,
}
HUNDRED_WORDS = {"sau", "so", "hundred", "सौ", "सो"}

SMALL_WORDS = {"small", "chhota", "chota", "chhoti", "choti", "little", "छोटा", "छोटी", "छोटे"}
LARGE_WORDS = {"big", "large", "bada", "badi", "बड़ा", "बड़ी", "बड़े", "बडा", "बडी"}
LIQUID_CONTAINER_WORDS = {"bottle", "botal", "bottles", "बोतल"}

# STT spelling variants (नुक़्ता, ॉ/ो, aspiration, vowel length) are folded on both sides.
BRAND_ALIASES = fold_keys(BRAND_ALIASES, name="BRAND_ALIASES")
KEYWORD_ALIASES = fold_keys(KEYWORD_ALIASES, name="KEYWORD_ALIASES")
UNIT_ALIASES = fold_keys(UNIT_ALIASES, name="UNIT_ALIASES")
NUMBER_WORDS = fold_keys(NUMBER_WORDS, name="NUMBER_WORDS")
HUNDRED_WORDS = fold_set(HUNDRED_WORDS)
SMALL_WORDS = fold_set(SMALL_WORDS)
LARGE_WORDS = fold_set(LARGE_WORDS)
LIQUID_CONTAINER_WORDS = fold_set(LIQUID_CONTAINER_WORDS)
