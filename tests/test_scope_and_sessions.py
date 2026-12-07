"""Step 2: session identity binding, identity gate, scoped reads, quotes and audit."""

from __future__ import annotations

import inspect
from datetime import timedelta

import pytest

from app.business.catalogue import Catalogue, stock_status
from app.business.errors import (
    AccessDenied,
    CallNotPermitted,
    IdentityNotVerified,
    NotFound,
    SessionClosed,
)
from app.business.scope import DistributorScope, RetailerScope
from app.business.sessions import SessionManager
from app.domain.models import QuoteIssue, StockStatus
from app.domain.money import format_inr, line_total_paise
from tests.conftest import contact_of


@pytest.fixture
def env(db_conn, clock):
    catalogue = Catalogue(db_conn)
    sessions = SessionManager(db_conn, clock)

    def outbound(retailer_id: str, verify: bool = True) -> RetailerScope:
        ctx = sessions.start_outbound(contact_of(db_conn, retailer_id))
        if verify:
            sessions.confirm_identity(ctx.session_id)
        return RetailerScope(db_conn, clock, catalogue, ctx.session_id)

    return db_conn, clock, catalogue, sessions, outbound


def audit_kinds(conn, session_id):
    return [(r[0], r[1]) for r in conn.execute(
        "SELECT kind, action FROM audit_events WHERE session_id = ? ORDER BY event_id", (session_id,))]


# --------------------------------------------------------------------------- money / clock


@pytest.mark.parametrize(("paise", "text"), [
    (0, "₹0"), (16800, "₹168"), (168000, "₹1,680"), (16850, "₹168.50"),
    (12345678900, "₹12,34,56,789"), (10000000, "₹1,00,000"), (-500, "-₹5"),
])
def test_format_inr_indian_grouping(paise, text):
    assert format_inr(paise) == text


def test_money_requires_integers():
    with pytest.raises(TypeError):
        line_total_paise(168.0, 2)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        format_inr(1.5)  # type: ignore[arg-type]


def test_clock_rejects_naive_and_backwards(clock):
    from datetime import datetime

    with pytest.raises(ValueError):
        clock.set(datetime(2026, 11, 20, 17, 0))
    with pytest.raises(ValueError):
        clock.advance(timedelta(minutes=-1))
    assert clock.iso() == "2026-11-20T17:00:00+05:30"


# --------------------------------------------------------------------------- identity gate


def test_unverified_outbound_exposes_only_greeting(env):
    conn, _, _, _, outbound = env
    scope = outbound("R063", verify=False)
    assert scope.greeting_info().retailer_name == "Mahalaxmi Mart"
    for call in (scope.context, scope.history, scope.stock,
                 lambda: scope.resolve("Parachute"), lambda: scope.quote("P001", 1)):
        with pytest.raises(IdentityNotVerified):
            call()
    denied = [a for k, a in audit_kinds(conn, scope.session_id) if k == "access_denied"]
    assert denied == ["get_my_context", "get_my_history", "get_mapped_stock",
                      "search_catalogue", "quote"]


def test_cs15_wrong_party_closes_without_disclosure(env):
    conn, _, _, sessions, outbound = env
    scope = outbound("R063", verify=False)
    sessions.mark_wrong_party(scope.session_id)
    row = conn.execute("SELECT outcome, identity_verified FROM sessions WHERE session_id=?",
                       (scope.session_id,)).fetchone()
    assert tuple(row) == ("wrong_party", 0)
    with pytest.raises(SessionClosed):
        scope.history()
    with pytest.raises(SessionClosed):
        sessions.confirm_identity(scope.session_id)


def test_do_not_call_blocks_outbound_but_not_inbound(env):
    conn, clock, catalogue, sessions, _ = env
    with pytest.raises(CallNotPermitted):
        sessions.start_outbound(contact_of(conn, "R001"))
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    assert conn.execute("SELECT kind FROM audit_events").fetchone()[0] == "call_blocked"

    ctx = sessions.start_inbound(contact_of(conn, "R001"))
    assert ctx.identity_verified and ctx.mode == "inbound_assistance"
    assert RetailerScope(conn, clock, catalogue, ctx.session_id).context().name == "Sharma Traders"


def test_unknown_contact_token_rejected(env):
    _, _, _, sessions, _ = env
    with pytest.raises(NotFound):
        sessions.start_outbound("TEST-9999")


# --------------------------------------------------------------------------- scoping / privacy


def test_scope_methods_never_accept_identity_arguments():
    forbidden = {"retailer_id", "distributor_id", "session", "session_id", "contact_id"}
    for cls in (RetailerScope, DistributorScope):
        for name, fn in inspect.getmembers(cls, inspect.isfunction):
            if name.startswith("_"):
                continue
            params = set(inspect.signature(fn).parameters) - {"self"}
            assert not params & forbidden, f"{cls.__name__}.{name} accepts {params & forbidden}"


def test_history_is_isolated_per_session(env):
    conn, *_, outbound = env
    a, b = outbound("R063"), outbound("R059")
    for scope, rid in ((a, "R063"), (b, "R059")):
        expected = {r[0] for r in conn.execute(
            "SELECT sku_id FROM purchase_history WHERE retailer_id = ?", (rid,))}
        assert {h.sku_id for h in scope.history()} == expected


def test_history_days_follow_simulation_clock(env):
    conn, clock, *_, outbound = env
    scope = outbound("R063")
    clock.set(clock.now().replace(hour=9))  # same day: elapsed days unchanged
    source = dict(conn.execute(
        "SELECT sku_id, source_days_since FROM purchase_history WHERE retailer_id='R063'").fetchall())
    assert {h.sku_id: h.days_since_order for h in scope.history()} == source
    clock.advance(timedelta(days=3))
    assert all(h.days_since_order == source[h.sku_id] + 3 for h in scope.history())


def test_stock_is_mapped_distributor_only(env):
    _, *_, outbound = env
    r063, r059 = outbound("R063"), outbound("R059")  # D007, D006
    assert {s.sku_id: s.available_units for s in r063.stock(["P001"])} == {"P001": 26}
    assert {s.sku_id: s.available_units for s in r059.stock(["P001"])} == {"P001": 0}
    assert len(r063.stock()) == 20
    with pytest.raises(NotFound):
        r063.stock(["P999"])


def test_roles_cannot_cross(env):
    conn, clock, catalogue, sessions, outbound = env
    retailer = outbound("R063")
    dist_ctx = sessions.start_distributor("D007")
    with pytest.raises(AccessDenied):
        DistributorScope(conn, clock, catalogue, retailer.session_id).my_retailers()
    with pytest.raises(AccessDenied):
        RetailerScope(conn, clock, catalogue, dist_ctx.session_id).history()
    dist = DistributorScope(conn, clock, catalogue, dist_ctx.session_id)
    ids = [rid for rid, _ in dist.my_retailers()]
    assert len(ids) == 10 and "R063" in ids and "R059" not in ids


def test_stock_status_derivation_matches_workbook_labels(db_conn):
    label = {"Available": StockStatus.AVAILABLE, "Low stock": StockStatus.LOW,
             "Out of stock": StockStatus.OUT_OF_STOCK}
    for units, source in db_conn.execute("SELECT source_units, source_status FROM distributor_inventory"):
        assert stock_status(units) == label[source]


# --------------------------------------------------------------------------- quotes


def test_quote_feasible_line(env):
    _, *_, outbound = env
    q = outbound("R063").quote("P001", 15)  # CS04 final quantity
    assert q.feasible and q.issues == []
    assert q.line_total_paise == 15 * 17600 and format_inr(q.line_total_paise) == "₹2,640"
    assert q.max_feasible_quantity == 26


def test_quote_exceeds_stock_cs13(env):
    _, *_, outbound = env
    q = outbound("R083").quote("P006", 8)  # only 1 unit at D009
    assert not q.feasible and q.issues == [QuoteIssue.EXCEEDS_STOCK]
    assert q.max_feasible_quantity == 1


def test_quote_out_of_stock_cs03(env):
    _, *_, outbound = env
    q = outbound("R059").quote("P001", 5)
    assert not q.feasible and QuoteIssue.OUT_OF_STOCK in q.issues
    assert q.max_feasible_quantity == 0


@pytest.mark.parametrize("qty", [0, -3, True])
def test_quote_rejects_invalid_quantity(env, qty):
    _, *_, outbound = env
    q = outbound("R063").quote("P001", qty)
    assert not q.feasible and QuoteIssue.INVALID_QUANTITY in q.issues
    assert q.quantity == 0 and q.line_total_paise == 0


def test_quote_unknown_sku(env):
    _, *_, outbound = env
    with pytest.raises(NotFound):
        outbound("R063").quote("P999", 1)


def test_resolve_uses_own_history_for_ordering(env):
    _, *_, outbound = env
    # R063 bought P006 and P007 (both Saffola Gold packs): both stay candidates, no guess.
    result = outbound("R063").resolve("Saffola Gold")
    assert result.status.value == "ambiguous" and set(result.candidates) == {"P006", "P007"}
    assert result.suggested_sku_id is None
