"""Devanagari spelling folding for matching STT output against lexicons.

Whisper's Hindi output varies in spelling for the same spoken word (nukta, chandrabindu vs
anusvara, aspirated vs unaspirated consonants, ॉ vs ो, vowel length). Folding is applied to *both*
the transcript tokens and every lexicon entry, so matching is symmetric. It is used only for
matching, never for display or for anything spoken back.
"""

from __future__ import annotations

import re
from functools import lru_cache

_NUKTA = "़"
_MAP = str.maketrans({
    "ँ": "ं", "ॉ": "ो", "ऑ": "ओ", "ॅ": "े", "ऍ": "ए",
    "ख": "क", "घ": "ग", "छ": "च", "झ": "ज", "ठ": "ट", "ढ": "ड", "थ": "त", "ध": "द",
    "फ": "प", "भ": "ब", "ऋ": "रि", "ृ": "ि", "ई": "इ", "ी": "ि", "ऊ": "उ", "ू": "ु",
    "ऐ": "ए", "ै": "े",
})
# औ/ौ are deliberately kept: नौ (nine) must not fold into नो (English "no").
_NASAL_CLUSTER = re.compile(r"[नमणङञ]्(?=[क-ह])")   # पन्द्रह -> पंद्रह
_FINAL_YE = re.compile(r"ये$")                      # चाहिये -> चाहिए
_FINAL_NASAL = re.compile(r"(?<=[ािीुूेैोौ])ं$")   # फों -> फोन
# Final ह / ा are NOT folded: बारह (12) must never equal बार ("times", as in पिछली बार).
# Number-word spelling variants are listed explicitly in the lexicons instead.


@lru_cache(maxsize=8192)
def fold(token: str) -> str:
    """Fold one token (non-Devanagari tokens are returned unchanged)."""
    if not any("ऀ" <= ch <= "ॿ" for ch in token):
        return token
    t = token.replace(_NUKTA, "").translate(_MAP)
    t = _NASAL_CLUSTER.sub("ं", t)
    t = _FINAL_YE.sub("ए", t)
    t = _FINAL_NASAL.sub("न", t)
    return t


def fold_phrase(phrase: str) -> str:
    return " ".join(fold(w) for w in phrase.split())


def fold_set(words) -> set[str]:
    """Lexicon set -> folded set (Latin entries unchanged)."""
    return {fold_phrase(w) for w in words}


def fold_keys(table: dict, *, name: str = "table") -> dict:
    """Lexicon dict -> dict with folded keys. Two spellings folding together must agree."""
    out: dict = {}
    for key, value in table.items():
        k = fold_phrase(key)
        if k in out and out[k] != value:
            raise ValueError(f"{name}: {key!r} folds onto an entry with a different meaning")
        out[k] = value
    return out


# --------------------------------------------------------------------------- STT clean-up
# Systematic Whisper word-boundary errors on Hindi number / unit speech (observed in the
# Step 7 bench). Applied to raw text before tokenising, by both the rules and the resolver.
_STT_FIXES = [
    (re.compile(r"एम\.?\s*ए?ल\.?(?=\s|$|[,।])"), " एमएल "),                 # "एम ल", "एम.एल."
    (re.compile(r"\bm\.?\s?l\b\.?", re.IGNORECASE), " ml "),                 # "M.L.", "m l"
    (re.compile(r"पा[ंँ]?[चज]्?\s?[छसज]्?[ोौ](?=\s|$|[,।])"), "पांच सौ"),        # पांच्छो, पाज्सो
    (re.compile(r"(?<=[ऀ-ॿ])बजे"), " बजे"),                                    # पाजबजे
    (re.compile(r"(?<=[ऀ-ॿ])(मत|नहीं)(?=कर)"), r" \1 "),                       # मतकरना
    (re.compile(r"(?<=\s)मत(?=कर)"), "मत "),
    (re.compile(r"हटादो"), "हटा दो"),
    (re.compile(r"(ग्यार|बार|तेर|चौद|पंद्र|पन्द्र|सोल|सत्र|अठार) (?:ह|है) ?"
                r"(?=पीस|पैकेट|डब्बे|डिब्बे|बोतल)"), r"\1ह "),                    # बार हपीस
]


def clean_stt(text: str) -> str:
    for pattern, repl in _STT_FIXES:
        text = pattern.sub(repl, text)
    return text
