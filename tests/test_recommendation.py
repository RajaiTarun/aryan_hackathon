"""Step 5: CPU recommendation policy, privacy-safe fallback and explanation fidelity."""

from __future__ import annotations

import inspect
from datetime import timedelta

import pytest

from app.business.catalogue import Catalogue
from app.business.errors import IdentityNotVerified
from app.business.orders import CartService
from app.business.sessions import SessionManager
from app.recommendation.cohorts import MIN_PEERS, MIN_SUPPORT, peer_ranked_skus
from app.recommendation.explain import audit_explanations
from app.recommendation.policy import (
    Kind,
    ReasonCode,
    RecommendationService,
    SuppressReason,
    base_quantity,
    implied_interval_days,
)
from tests.conftest import contact_of


@pytest.fixture
def env(db_conn, clock):
    catalogue = Catalogue(db_conn)
    sessions = SessionManager(db_conn, clock)

    def svc(retailer_id: str) -> RecommendationService:
        ctx = sessions.start_inbound(contact_of(db_conn, retailer_id))
        return RecommendationService(db_conn, clock, catalogue, ctx.session_id)

    return db_conn, clock, catalogue, sessions, svc


def primary(recs):
    return [(r.sku_id, r.proposed_units) for r in recs.primary]


def suppressed(recs):
    return {(s.sku_id, s.reason) for s in recs.suppressed}


# --------------------------------------------------------------------------- formulas


@pytest.mark.parametrize(("last", "prev", "expected"), [(8, 11, 10), (7, 7, 7), (9, 8, 9), (1, 2, 2), (0, 0, 0)])
def test_base_quantity_round_half_up(last, prev, expected):
    assert base_quantity(last, prev) == expected


def test_implied_interval():
    assert implied_interval_days(8, 14) == pytest.approx(30 * 8 / 14)
    assert implied_interval_days(0, 5) is None and implied_interval_days(5, 0) is None


# --------------------------------------------------------------------------- demo fixtures


def test_r063_gold_primary_and_new_oats_cross_sell(env):
    *_, svc = env
    recs = svc("R063").recommend()
    assert primary(recs) == [("P006", 10), ("P014", 7), ("P016", 6)]
    top = recs.primary[0]
    assert top.urgency == pytest.approx(37 / (30 * 8 / 14), abs=1e-3)
    assert top.facts["implied_interval_days"] == pytest.approx(17.1)
    assert recs.cross_sell.sku_id == "P009" and recs.cross_sell.kind == Kind.CROSS_SELL
    assert ReasonCode.NEW_TO_ASSORTMENT in recs.cross_sell.reason_codes
    assert recs.cross_sell.proposed_units is None  # no own history: ask, never invent a quantity
    assert ("P018", SuppressReason.BASKET_GUIDE) in suppressed(recs)  # max 3 / soft basket guide


def test_r083_suggestion_capped_by_stock_triggers_cs13(env):
    *_, svc = env
    top = svc("R083").recommend().primary[0]
    assert (top.sku_id, top.proposed_units, top.facts["suggested_before_stock"]) == ("P006", 1, 8)
    assert {ReasonCode.STOCK_CAPPED, ReasonCode.LOW_STOCK} <= set(top.reason_codes)


def test_r042_gold_hint_suppressed_by_stock(env):
    *_, svc = env
    recs = svc("R042").recommend()
    assert ("P006", SuppressReason.OUT_OF_STOCK) in suppressed(recs)
    assert all(r.sku_id not in {"P006", "P007"} for r in recs.primary)
    assert recs.cross_sell is None


def test_r062_trade_up_when_200ml_out_of_stock(env):
    *_, svc = env
    recs = svc("R062").recommend()
    assert ("P002", SuppressReason.OUT_OF_STOCK) in suppressed(recs)
    assert (recs.cross_sell.sku_id, recs.cross_sell.kind) == ("P001", Kind.TRADE_UP)


@pytest.mark.parametrize(("mode", "units"), [("conservative", 8), ("standard", 10), ("generous", 11)])
def test_quantity_modes_use_per_order_bounds(env, mode, units):
    *_, svc = env
    assert svc("R063").recommend(mode).primary[0].proposed_units == units  # P006 last 8, prev 11


# --------------------------------------------------------------------------- dynamic suppression


def test_rejection_suppresses_sku_for_30_days(env):
    _, clock, _, _, svc = env
    s = svc("R063")
    s.record_feedback("P006", "rejected")
    assert ("P006", SuppressReason.REJECTED_RECENTLY) in suppressed(s.recommend())
    clock.advance(timedelta(days=31))
    assert s.recommend().primary[0].sku_id == "P006"


def test_rejected_cross_sell_moves_to_next_candidate(env):
    *_, svc = env
    s = svc("R063")
    s.record_feedback("P009", "rejected")
    recs = s.recommend()
    assert recs.cross_sell.sku_id == "P010"
    assert ("P009", SuppressReason.REJECTED_RECENTLY) in suppressed(recs)


def test_item_already_in_cart_not_pitched_again(env):
    db_conn, clock, catalogue, _, svc = env
    s = svc("R063")
    CartService(db_conn, clock, catalogue, s.session_id).set_quantity("P006", 10)
    recs = s.recommend()
    assert ("P006", SuppressReason.ALREADY_IN_CART) in suppressed(recs)
    assert "P006" not in [r.sku_id for r in recs.primary]


def test_captured_order_resets_sku_urgency(env):
    db_conn, clock, catalogue, _, svc = env
    s = svc("R063")
    cart = CartService(db_conn, clock, catalogue, s.session_id)
    cart.set_quantity("P006", 10)
    summary = cart.prepare_summary()
    cart.playback_finished(summary.utterance_id, summary.generation)
    cart.confirm(summary.utterance_id, "haan")
    skus = [r.sku_id for r in s.recommend().primary]
    assert "P006" not in skus and skus[0] == "P014"


def test_unknown_feedback_kind_rejected(env):
    *_, svc = env
    with pytest.raises(ValueError):
        svc("R063").record_feedback("P006", "maybe")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- fidelity + privacy


def test_explanation_fidelity_is_complete_for_every_retailer(env):
    db_conn, clock, *_, svc = env
    emitted = 0
    for (rid,) in db_conn.execute("SELECT retailer_id FROM retailers ORDER BY retailer_id").fetchall():
        report = audit_explanations(db_conn, clock, rid, svc(rid).recommend())
        assert report.unsupported == [], (rid, report.unsupported)
        emitted += report.emitted
    assert emitted > 900


def test_fidelity_audit_catches_false_reasons_and_facts(env):
    db_conn, clock, *_, svc = env
    recs = svc("R063").recommend()
    top = recs.primary[0]
    lie = top.model_copy(update={
        "reason_codes": top.reason_codes + [ReasonCode.NEW_TO_ASSORTMENT, ReasonCode.STOCK_CAPPED],
        "facts": {**top.facts, "last_qty": 99}})
    report = audit_explanations(db_conn, clock, "R063", recs.model_copy(update={"primary": [lie]}))
    assert ("P006", "new_to_assortment") in report.unsupported
    assert ("P006", "stock_capped") in report.unsupported
    assert ("P006", "fact:last_qty") in report.unsupported
    assert report.fidelity < 1


def test_speakable_payload_has_no_peer_or_diagnostic_data(env):
    *_, svc = env
    recs = svc("R059").recommend()  # R059's cross-sell comes from the cohort fallback
    payload = recs.cross_sell.speakable()
    assert ReasonCode.POPULAR_SIMILAR_OUTLETS.value in payload["reasons"]
    assert set(payload) == {"sku_id", "product", "kind", "units", "unit_price_paise", "reasons"}
    assert not any(isinstance(v, str) and "R0" in v for v in payload.values())


def test_cohort_fallback_meets_thresholds_and_excludes_target(env):
    db_conn, *_ = env
    ranked, label = peer_ranked_skus(db_conn, "R059")
    assert label == "outlet_type" and ranked
    outlet = db_conn.execute("SELECT outlet_type FROM retailers WHERE retailer_id='R059'").fetchone()[0]
    peers = [r[0] for r in db_conn.execute(
        "SELECT retailer_id FROM retailers WHERE outlet_type = ? AND retailer_id != 'R059'", (outlet,))]
    assert len(peers) >= MIN_PEERS
    for sku in ranked:
        support = db_conn.execute(
            f"SELECT COUNT(DISTINCT retailer_id) FROM purchase_history WHERE sku_id = ? "
            f"AND retailer_id IN ({','.join('?' * len(peers))})", [sku, *peers]).fetchone()[0]
        assert support >= MIN_SUPPORT


def test_small_cohort_falls_back_to_wider_group(env):
    db_conn, *_ = env
    db_conn.execute("UPDATE retailers SET outlet_type = 'Kiosk' WHERE retailer_id IN ('R059', 'R060')")
    _, label = peer_ranked_skus(db_conn, "R059")
    assert label == "all_retailers"


def test_cohort_fallback_restricted_to_preferred_brands_and_new_skus(env):
    db_conn, *_, svc = env
    for (rid,) in db_conn.execute("SELECT retailer_id FROM retailer_preferences "
                                  "WHERE cross_sell_hint = 'No clear opportunity'").fetchall():
        cross = svc(rid).recommend().cross_sell
        if cross is None:
            continue
        brands = {r[0] for r in db_conn.execute(
            "SELECT brand FROM retailer_brand_preferences WHERE retailer_id = ?", (rid,))}
        owned = {r[0] for r in db_conn.execute(
            "SELECT sku_id FROM purchase_history WHERE retailer_id = ?", (rid,))}
        assert cross.brand in brands and cross.sku_id not in owned


def test_recommendations_require_verified_identity(env):
    db_conn, clock, catalogue, sessions, _ = env
    ctx = sessions.start_outbound(contact_of(db_conn, "R063"))
    with pytest.raises(IdentityNotVerified):
        RecommendationService(db_conn, clock, catalogue, ctx.session_id).recommend()


def test_every_recommendation_is_feasible(env):
    db_conn, *_, svc = env
    for (rid,) in db_conn.execute("SELECT retailer_id FROM retailers").fetchall():
        recs = svc(rid).recommend()
        assert len(recs.primary) <= 3
        for r in recs.primary + ([recs.cross_sell] if recs.cross_sell else []):
            assert r.available_units >= 1
            assert r.proposed_units is None or 1 <= r.proposed_units <= r.available_units
            assert r.requires_confirmation


def test_service_has_no_identity_arguments():
    forbidden = {"retailer_id", "distributor_id", "session_id", "contact_id"}
    for name, fn in inspect.getmembers(RecommendationService, inspect.isfunction):
        if not name.startswith("_"):
            assert not set(inspect.signature(fn).parameters) & forbidden, name
