"""Text normalisation for speech (plan V5 §5: pronunciation alias dictionary, number rendering).

The screen shows the template text unchanged; only the TTS input is normalised:
- Hindi: catalogue/brand words -> approved Devanagari spellings, numbers, rupees and times
  -> Hindi words, reference codes -> spelled characters.
- English: rupees and units expanded, codes spelled, times as "6 PM".
The alias table is deliberately separate from SKU IDs and from STT aliases. It needs review
by a competent Hindi listener before claims of pronunciation quality are made.
"""

from __future__ import annotations

import re

# Approved Hindi pronunciations (longest phrases first when applied).
HINDI_ALIASES: dict[str, str] = {
    "Marico": "मैरिको",
    "Parachute Advansed": "पैराशूट एडवांस्ड",
    "Parachute": "पैराशूट",
    "Saffola": "सफ़ोला",
    "Livon": "लिवॉन",
    "Set Wet": "सेट वेट",
    "Nihar Naturals": "निहार नेचुरल्स",
    "Nihar": "निहार",
    "Coconut Oil": "कोकोनट ऑयल",
    "Hair Cream": "हेयर क्रीम",
    "Hair Gel": "हेयर जेल",
    "Aloe Vera": "एलो वेरा",
    "Peanut Butter": "पीनट बटर",
    "Masala Oats": "मसाला ओट्स",
    "Jasmine": "जैस्मिन",
    "Gold": "गोल्ड",
    "Active": "एक्टिव",
    "Oats": "ओट्स",
    "Serum": "सीरम",
    "Deodorant": "डियोडरेंट",
    "Honey": "हनी",
    "Kirana": "किराना",
    "Store": "स्टोर",
    "Mart": "मार्ट",
    "General": "जनरल",
    "Provision": "प्रोविज़न",
    "Provisions": "प्रोविज़न्स",
    "Agency": "एजेंसी",
    "Traders": "ट्रेडर्स",
    "Enterprises": "एंटरप्राइज़ेज़",
    "Supermarket": "सुपरमार्केट",
    "Stores": "स्टोर्स",
    # Words used in the workbook's retailer names (greeting: "क्या मेरी बात ... से हो रही है?").
    "Traders": "ट्रेडर्स", "Needs": "नीड्स", "Daily": "डेली", "Ganesh": "गणेश", "Anand": "आनंद",
    "Sri": "श्री", "Om": "ओम", "Mahalaxmi": "महालक्ष्मी", "Lakshmi": "लक्ष्मी", "Patel": "पटेल",
    "Krishna": "कृष्णा", "Friends": "फ्रेंड्स", "Balaji": "बालाजी", "Super": "सुपर",
    "National": "नेशनल", "A1": "ए वन", "Sharma": "शर्मा", "Gupta": "गुप्ता", "City": "सिटी",
    "Sai": "साई", "New": "न्यू", "Mohammed": "मोहम्मद", "Modern": "मॉडर्न", "Bharat": "भारत",
    "Royal": "रॉयल", "Kumar": "कुमार",
}
HINDI_UNITS = {"ml": "एम एल", "litre": "लीटर", "kg": "किलो", "g": "ग्राम"}
ENGLISH_UNITS = {"ml": "millilitre", "litre": "litre", "kg": "kilo", "g": "grams"}

_HI_0_99 = (
    "शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह "
    "उन्नीस बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस "
    "तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चवालीस "
    "पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरेपन चौवन पचपन छप्पन सत्तावन "
    "अट्ठावन उनसठ साठ इकसठ बासठ तिरेसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर "
    "बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी अस्सी इक्यासी बयासी तिरासी "
    "चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानबे बानबे तिरानबे चौरानबे पचानबे "
    "छियानबे सत्तानबे अट्ठानबे निन्यानबे").split()
assert len(_HI_0_99) == 100
HINDI_0_99 = _HI_0_99   # also used by the rule interpreter to read spoken numbers

_EN_0_19 = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
            "fourteen fifteen sixteen seventeen eighteen nineteen").split()
_EN_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def hindi_number(n: int) -> str:
    """Indian-system Hindi words: 1680 -> 'एक हज़ार छह सौ अस्सी', 125000 -> 'एक लाख पच्चीस हज़ार'."""
    if n < 0:
        return "माइनस " + hindi_number(-n)
    if n < 100:
        return _HI_0_99[n]
    parts = []
    for size, word in ((10_000_000, "करोड़"), (100_000, "लाख"), (1000, "हज़ार"), (100, "सौ")):
        if n >= size:
            parts.append(f"{hindi_number(n // size)} {word}")
            n %= size
    if n:
        parts.append(_HI_0_99[n])
    return " ".join(parts)


def english_number(n: int) -> str:
    if n < 0:
        return "minus " + english_number(-n)
    if n < 20:
        return _EN_0_19[n]
    if n < 100:
        return _EN_TENS[n // 10] + ("" if n % 10 == 0 else "-" + _EN_0_19[n % 10])
    parts = []
    for size, word in ((10_000_000, "crore"), (100_000, "lakh"), (1000, "thousand"), (100, "hundred")):
        if n >= size:
            parts.append(f"{english_number(n // size)} {word}")
            n %= size
    if n:
        parts.append(english_number(n))
    return " ".join(parts)


def _number(n: int, language: str) -> str:
    return hindi_number(n) if language == "Hindi" else english_number(n)


def _hindi_time(h: int, m: int) -> str:
    period = "सुबह" if 4 <= h < 12 else "दोपहर" if 12 <= h < 16 else "शाम" if 16 <= h < 20 else "रात"
    h12 = h % 12 or 12
    if m == 0:
        return f"{period} {hindi_number(h12)} बजे"
    return f"{period} {hindi_number(h12)} बजकर {hindi_number(m)} मिनट"


def _english_time(h: int, m: int) -> str:
    suffix = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    if m == 0:
        return f"{english_number(h12)} {suffix}"
    minutes = english_number(m) if m >= 10 else f"oh {english_number(m)}"
    return f"{english_number(h12)} {minutes} {suffix}"


_CODE = re.compile(r"\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
_HI_LETTERS = {
    "A": "ए", "B": "बी", "C": "सी", "D": "डी", "E": "ई", "F": "एफ", "G": "जी", "H": "एच",
    "I": "आई", "J": "जे", "K": "के", "L": "एल", "M": "एम", "N": "एन", "O": "ओ", "P": "पी",
    "Q": "क्यू", "R": "आर", "S": "एस", "T": "टी", "U": "यू", "V": "वी", "W": "डब्ल्यू",
    "X": "एक्स", "Y": "वाई", "Z": "ज़ेड"}


def _spell(code: str, language: str) -> str:
    out = []
    for ch in code.replace("-", ""):
        if ch.isdigit():
            out.append(_number(int(ch), language))
        else:
            out.append(_HI_LETTERS.get(ch, ch) if language == "Hindi" else ch)
    return " ".join(out)


def normalize_for_tts(text: str, language: str) -> str:
    """Return the string to synthesise. Pure function; never changes meaning or numbers."""
    s = text
    if language == "Hindi":  # approved names first (so "A1" is a name, not a code)
        for latin in sorted(HINDI_ALIASES, key=len, reverse=True):
            s = re.sub(rf"\b{re.escape(latin)}\b", HINDI_ALIASES[latin], s)
    # Reference codes first (CMP-0001, ESC-0002, order refs) so digits are spelled, not read as amounts.
    s = _CODE.sub(lambda m: _spell(m.group(0), language), s)
    # Times: 18:00 -> शाम छह बजे / 6 PM
    s = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b",
               lambda m: (_hindi_time if language == "Hindi" else _english_time)(
                   int(m.group(1)), int(m.group(2))), s)
    # Rupees: ₹1,680 -> एक हज़ार छह सौ अस्सी रुपये / 1680 rupees
    s = re.sub(r"₹\s?(\d{1,3}(?:,\d{2,3})+|\d+)", lambda m: f"{_number(int(m.group(1).replace(',', '')), language)} "
               + ("रुपये" if language == "Hindi" else "rupees"), s)
    s = s.replace("×", " ")
    units = HINDI_UNITS if language == "Hindi" else ENGLISH_UNITS
    s = re.sub(r"(\d+(?:\.\d+)?)\s?(ml|litre|kg|g)\b",
               lambda m: f"{m.group(1)} {units[m.group(2)]}", s)
    if language == "Hindi":
        s = re.sub(r"\b(\d+)\.5\b", lambda m: "साढ़े " + hindi_number(int(m.group(1))), s)
    s = re.sub(r"\b\d+\b", lambda m: _number(int(m.group(0)), language), s)
    s = re.sub(r"[ \t]+", " ", s).strip()
    return s


def split_sentences(text: str) -> list[str]:
    """Natural TTS segments: sentence ends in Hindi (।) or English (. ? !), keeping punctuation."""
    parts = re.split(r"(?<=[।.?!])\s+", text.strip())
    return [p for p in (x.strip() for x in parts) if p]
