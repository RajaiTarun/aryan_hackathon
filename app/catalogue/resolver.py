"""Deterministic product resolution from a spoken/STT product phrase.

Rules (plan V5 §8.3, CS12):
- Only an unambiguous match returns RESOLVED. Anything else returns candidates so the
  controller asks a clarifying question; a ``suggested_sku_id`` is a hint to confirm,
  never permission to add to the cart.
- Quantities are not parsed here. "10 litres of Saffola Gold" must reach this module as
  the product phrase "Saffola Gold" plus a separate quantity; a volume that matches no
  pack returns PACK_UNAVAILABLE rather than a guess.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Iterable

from app.catalogue.text import clean_stt, fold
from app.catalogue.aliases import (
    BRAND_ALIASES,
    CORE_LINE,
    HUNDRED_WORDS,
    KEYWORD_ALIASES,
    LARGE_WORDS,
    LIQUID_CONTAINER_WORDS,
    NUMBER_WORDS,
    PRODUCT_KEYWORDS,
    SMALL_WORDS,
    UNIT_ALIASES,
)
from app.domain.models import Ambiguity, Product, ResolveResult, ResolveStatus

_PACK_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ml|litre|liter|l|g|kg)\s*$", re.IGNORECASE)


def parse_pack_size(pack_size: str) -> tuple[float, str] | None:
    """'500 ml' -> (500, 'ml'); '1 litre' -> (1000, 'ml'); '1 kg' -> (1000, 'g')."""
    m = _PACK_RE.match(pack_size)
    if not m:
        return None
    amount, unit = float(m.group(1)), m.group(2).lower()
    return _normalise(amount, UNIT_ALIASES.get(unit, unit))


def _normalise(amount: float, unit: str) -> tuple[float, str]:
    if unit == "l":
        return amount * 1000, "ml"
    if unit == "kg":
        return amount * 1000, "g"
    return amount, unit


def describe_pack(amount: float, unit: str) -> str:
    if unit == "ml" and amount >= 1000:
        value = amount / 1000
        return f"{value:g} litre"
    if unit == "g" and amount >= 1000:
        return f"{amount / 1000:g} kg"
    return f"{amount:g} {unit}"


@dataclass(frozen=True)
class ParsedPhrase:
    brands: frozenset[str]
    keywords: frozenset[str]
    pack: tuple[float, str] | None
    size_hint: str | None  # "small" | "large"
    liquid: bool


_TOKEN_RE = re.compile(r"[a-z]+|\d+(?:\.\d+)?|[ऀ-ॿ]+", re.IGNORECASE)


def _tokens(text: str) -> list[str]:
    text = text.lower().replace("½", " 0.5 ")
    text = re.sub(r"(\d)([a-zऀ-ॿ])", r"\1 \2", text)  # 500ml -> 500 ml
    text = re.sub(r"\b1\s*/\s*2\b", " 0.5 ", text)
    text = clean_stt(text)   # "एम ल" -> एमएल, "पांच्छो" -> पांच सौ, ...
    return [fold(t) for t in _TOKEN_RE.findall(text)]


FUZZY_MIN_LENGTH = 5
FUZZY_CUTOFF = 0.85


def _match_phrases(tokens: list[str], table: dict[str, str]) -> tuple[set[str], list[bool]]:
    """Return canonical values for phrases found (longest first) and a consumed-token mask.

    Exact phrase matches first; then a conservative fuzzy pass for single Latin-script
    tokens (STT spelling variants such as 'parachut', 'saffolla'). Short tokens are never
    fuzzy-matched to avoid false positives.
    """
    found: set[str] = set()
    used = [False] * len(tokens)
    phrases = sorted(table, key=lambda p: -len(p.split()))
    for phrase in phrases:
        parts = phrase.split()
        n = len(parts)
        for i in range(len(tokens) - n + 1):
            if not any(used[i:i + n]) and tokens[i:i + n] == parts:
                found.add(table[phrase])
                for j in range(i, i + n):
                    used[j] = True

    single_latin = [p for p in table if " " not in p and p.isascii() and len(p) >= FUZZY_MIN_LENGTH]
    for i, tok in enumerate(tokens):
        if used[i] or len(tok) < FUZZY_MIN_LENGTH or not tok.isascii() or not tok.isalpha():
            continue
        close = difflib.get_close_matches(tok, single_latin, n=1, cutoff=FUZZY_CUTOFF)
        if close:
            found.add(table[close[0]])
            used[i] = True
    return found, used


def _parse_pack(tokens: list[str]) -> tuple[float, str] | None:
    for i, tok in enumerate(tokens):
        unit = UNIT_ALIASES.get(tok)
        if unit is None or i == 0:
            continue
        j = i - 1
        multiplier = 1.0
        if tokens[j] in HUNDRED_WORDS:
            multiplier = 100.0
            j -= 1
            if j < 0:
                return _normalise(100.0, unit)
        prev = tokens[j]
        if re.fullmatch(r"\d+(?:\.\d+)?", prev):
            value = float(prev)
        elif prev in NUMBER_WORDS:
            value = NUMBER_WORDS[prev]
        elif multiplier == 100.0:
            value = 1.0  # "sau ml"
        else:
            continue
        return _normalise(value * multiplier, unit)
    return None


def parse_phrase(text: str) -> ParsedPhrase:
    tokens = _tokens(text)
    brands, used = _match_phrases(tokens, BRAND_ALIASES)
    remaining = [t if not u else "\0" for t, u in zip(tokens, used)]
    keywords, _ = _match_phrases(remaining, KEYWORD_ALIASES)
    token_set = set(tokens)
    size_hint = "small" if token_set & SMALL_WORDS else "large" if token_set & LARGE_WORDS else None
    return ParsedPhrase(
        brands=frozenset(brands),
        keywords=frozenset(keywords),
        pack=_parse_pack(tokens),
        size_hint=size_hint,
        liquid=bool(token_set & LIQUID_CONTAINER_WORDS),
    )


def resolve_product(
    text: str,
    products: Iterable[Product],
    history_skus: Iterable[str] = (),
) -> ResolveResult:
    catalogue = list(products)
    history = set(history_skus)
    phrase = parse_phrase(text)
    requested = describe_pack(*phrase.pack) if phrase.pack else None

    if not phrase.brands and not phrase.keywords:
        return ResolveResult(status=ResolveStatus.NOT_FOUND, requested_pack=requested)

    pool = [p for p in catalogue if not phrase.brands or p.brand in phrase.brands]
    assumed_line = None
    if phrase.keywords:
        scores = {p.sku_id: len(phrase.keywords & PRODUCT_KEYWORDS.get(p.product_name, set()))
                  for p in pool}
        best = max(scores.values(), default=0)
        if best == 0:
            return ResolveResult(status=ResolveStatus.NOT_FOUND, requested_pack=requested)
        pool = [p for p in pool if scores[p.sku_id] == best]
    elif len(phrase.brands) == 1:
        (brand,) = phrase.brands
        core = CORE_LINE.get(brand)
        if core:
            pool = [p for p in pool if p.product_name == core]
            assumed_line = core

    if phrase.liquid:
        liquids = [p for p in pool if p.pack_unit == "ml"]
        pool = liquids or pool

    if phrase.pack:
        matched = [p for p in pool if (p.pack_amount, p.pack_unit) == phrase.pack]
        if not matched:
            return ResolveResult(
                status=ResolveStatus.PACK_UNAVAILABLE,
                candidates=[p.sku_id for p in _order(pool, history)],
                requested_pack=requested,
                assumed_line=assumed_line,
            )
        pool = matched

    ordered = _order(pool, history)
    if len(ordered) == 1:
        return ResolveResult(status=ResolveStatus.RESOLVED, sku_id=ordered[0].sku_id,
                             candidates=[ordered[0].sku_id], assumed_line=assumed_line,
                             requested_pack=requested)

    same_line = len({p.product_name for p in ordered}) == 1
    ambiguity = Ambiguity.PACK if same_line else Ambiguity.VARIANT
    suggested = None
    sized = [p for p in ordered if p.pack_amount is not None]
    if phrase.size_hint and same_line and sized:
        pick = min if phrase.size_hint == "small" else max
        suggested = pick(sized, key=lambda p: p.pack_amount).sku_id
    else:
        in_history = [p for p in ordered if p.sku_id in history]
        if len(in_history) == 1:
            suggested = in_history[0].sku_id
    return ResolveResult(
        status=ResolveStatus.AMBIGUOUS,
        candidates=[p.sku_id for p in ordered],
        ambiguity=ambiguity,
        suggested_sku_id=suggested,
        assumed_line=assumed_line,
        requested_pack=requested,
    )


def _order(pool: list[Product], history: set[str]) -> list[Product]:
    return sorted(pool, key=lambda p: (p.sku_id not in history, p.pack_unit or "",
                                       p.pack_amount or 0, p.sku_id))
