"""Step 2: product phrase resolution. Ambiguity must produce candidates, never a guess."""

from __future__ import annotations

import pytest

from app.business.catalogue import Catalogue
from app.catalogue.resolver import describe_pack, parse_pack_size, resolve_product
from app.domain.models import Ambiguity, ResolveStatus
from app.storage.db import connect


@pytest.fixture(scope="module")
def products(imported_db):
    conn = connect(imported_db)
    items = Catalogue(conn).all()
    conn.close()
    return items


def test_every_pack_size_parses(products):
    assert all(p.pack_amount and p.pack_unit for p in products)
    assert parse_pack_size("1 litre") == (1000.0, "ml")
    assert parse_pack_size("1 kg") == (1000.0, "g")
    assert describe_pack(5000.0, "ml") == "5 litre"


@pytest.mark.parametrize(("phrase", "sku"), [
    ("Parachute 500 ml", "P001"),
    ("parachute 500ml", "P001"),
    ("पैराशूट 500 एमएल", "P001"),
    ("Parachute half litre", "P001"),
    ("paanch sau ml wala parachute", "P001"),
    ("parachute ek litre", "P003"),
    ("Parachute coconut oil 200 ml", "P002"),
    ("Saffola Gold 5 litre", "P007"),
    ("सफोला गोल्ड 1 लीटर", "P006"),
    ("masala oats", "P011"),
    ("Saffola oats 1 kg", "P010"),
    ("Nihar 200 ml", "P017"),
    ("hair cream", "P016"),
    ("set wet deo", "P015"),
    ("सेट वेट जेल", "P014"),
    ("Livon serum 50 ml", "P013"),
    ("jasmine", "P004"),
    ("advanced aloe vera", "P005"),
    ("शहद", "P019"),
    ("peanut butter", "P020"),
    ("Saffola Active", "P008"),
])
def test_unambiguous_phrases_resolve(products, phrase, sku):
    result = resolve_product(phrase, products)
    assert result.status == ResolveStatus.RESOLVED, result
    assert result.sku_id == sku


def test_cs12_parachute_small_bottle_requires_clarification(products):
    result = resolve_product("Parachute small bottle", products)
    assert result.status == ResolveStatus.AMBIGUOUS
    assert result.ambiguity == Ambiguity.PACK
    assert result.assumed_line == "Parachute Coconut Oil"
    assert set(result.candidates) == {"P001", "P002", "P003"}
    assert result.suggested_sku_id == "P002"  # smallest pack, offered for confirmation only
    assert result.sku_id is None


def test_brand_only_assumes_core_line_but_asks_pack(products):
    result = resolve_product("Parachute", products)
    assert result.status == ResolveStatus.AMBIGUOUS
    assert result.ambiguity == Ambiguity.PACK
    assert result.suggested_sku_id is None


def test_history_orders_candidates_and_suggests_known_sku(products):
    result = resolve_product("Parachute", products, history_skus=["P003"])
    assert result.candidates[0] == "P003"
    assert result.suggested_sku_id == "P003"
    assert result.status == ResolveStatus.AMBIGUOUS  # still must be confirmed


@pytest.mark.parametrize(("phrase", "expected"), [
    ("Saffola Gold", {"P006", "P007"}),
    ("Saffola", {"P006", "P007", "P008", "P009", "P010", "P011", "P019", "P020"}),
    ("saffola oats", {"P009", "P010", "P011"}),
    ("coconut oil", {"P001", "P002", "P003", "P017", "P018"}),
    ("set wet", {"P014", "P015"}),
])
def test_ambiguous_phrases_list_candidates(products, phrase, expected):
    result = resolve_product(phrase, products)
    assert result.status == ResolveStatus.AMBIGUOUS
    assert set(result.candidates) == expected
    assert result.sku_id is None


def test_volume_quantity_is_not_mistaken_for_a_pack(products):
    # "10 litres of Saffola Gold" is a quantity; the controller must handle it (README rule).
    result = resolve_product("saffola gold 10 litre", products)
    assert result.status == ResolveStatus.PACK_UNAVAILABLE
    assert result.requested_pack == "10 litre"
    assert set(result.candidates) == {"P006", "P007"}


@pytest.mark.parametrize("phrase", ["Parachute 2 litre", "Parachute 500 g"])
def test_nonexistent_pack_reported(products, phrase):
    assert resolve_product(phrase, products).status == ResolveStatus.PACK_UNAVAILABLE


@pytest.mark.parametrize(("phrase", "sku"), [
    ("parachut 500 ml", "P001"),
    ("saffolla gould 5 litre", "P007"),
    ("jasmin", "P004"),
    ("Saffola peanutt butter", "P020"),
])
def test_fuzzy_stt_spellings_resolve(products, phrase, sku):
    result = resolve_product(phrase, products)
    assert (result.status, result.sku_id) == (ResolveStatus.RESOLVED, sku)


@pytest.mark.parametrize("phrase", ["money", "golden biscuit", "serious", "jelly"])
def test_fuzzy_matching_avoids_false_positives(products, phrase):
    assert resolve_product(phrase, products).status == ResolveStatus.NOT_FOUND


@pytest.mark.parametrize("phrase", ["biscuits", "Parachute honey", "", "do"])
def test_unknown_phrases_not_found(products, phrase):
    assert resolve_product(phrase, products).status == ResolveStatus.NOT_FOUND
