"""Step 3: cart edits, summary playback gating, confirmation and transactional commit."""

from __future__ import annotations

import pytest

from app.business.catalogue import Catalogue
from app.business.errors import IdentityNotVerified, SessionClosed
from app.business.orders import CartService
from app.business.sessions import SessionManager
from app.business.units import volume_options
from app.domain.models import (
    ConfirmOutcome,
    EditOutcome,
    PlaybackOutcome,
    QuoteIssue,
    SummaryStatus,
)
from tests.conftest import contact_of


@pytest.fixture
def env(db_conn, clock):
    catalogue = Catalogue(db_conn)
    sessions = SessionManager(db_conn, clock)

    def cart_for(retailer_id: str, *, inbound: bool = False, verify: bool = True) -> CartService:
        token = contact_of(db_conn, retailer_id)
        ctx = sessions.start_inbound(token) if inbound else sessions.start_outbound(token)
        if verify and not inbound:
            sessions.confirm_identity(ctx.session_id)
        return CartService(db_conn, clock, catalogue, ctx.session_id)

    return db_conn, sessions, cart_for


def stock(conn, distributor_id, sku_id):
    return conn.execute("SELECT available_units FROM distributor_inventory "
                        "WHERE distributor_id = ? AND sku_id = ?", (distributor_id, sku_id)).fetchone()[0]


def read_back(cart: CartService):
    """Prepare a summary and simulate the client playing it to the end."""
    s = cart.prepare_summary()
    assert s.status == SummaryStatus.READY
    assert cart.playback_finished(s.utterance_id, s.generation).outcome == PlaybackOutcome.ACCEPTED
    return s


# --------------------------------------------------------------------------- happy path + CS04


def test_cs01_cs04_quantity_change_then_confirmed_order(env):
    conn, _, cart_for = env
    cart = cart_for("R063")  # D007, P001 stock 26
    assert cart.set_quantity("P001", 10).outcome == EditOutcome.APPLIED
    r = cart.set_quantity("P001", 15)  # replacement, not addition
    assert r.outcome == EditOutcome.APPLIED and r.cart.lines[0].quantity == 15
    assert r.cart.version == 2

    s = read_back(cart)
    assert s.total_paise == 15 * 17600
    result = cart.confirm(s.utterance_id, "haan, theek hai")
    assert result.outcome == ConfirmOutcome.COMMITTED
    order = result.order
    assert [(line.sku_id, line.quantity) for line in order.lines] == [("P001", 15)]
    assert order.total_paise == 264000 and order.status == "captured"
    assert stock(conn, "D007", "P001") == 11
    assert cart.cart().lines == []  # draft closed; a new order would start a new draft


def test_add_quantity_accumulates_and_remove_line(env):
    _, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 5)
    assert cart.add_quantity("P001", 3).cart.lines[0].quantity == 8
    cart.set_quantity("P014", 2)
    assert [line.sku_id for line in cart.cart().lines] == ["P001", "P014"]
    r = cart.remove_line("P001")
    assert r.outcome == EditOutcome.APPLIED and [line.sku_id for line in r.cart.lines] == ["P014"]
    assert cart.remove_line("P001").outcome == EditOutcome.NO_CHANGE
    assert cart.set_quantity("P014", 2).outcome == EditOutcome.NO_CHANGE  # no version bump


@pytest.mark.parametrize("delta", [0, -1, True])
def test_add_quantity_rejects_non_positive(env, delta):
    _, _, cart_for = env
    assert cart_for("R063").add_quantity("P001", delta).outcome == EditOutcome.REJECTED


# --------------------------------------------------------------------------- feasibility (CS03, CS13)


def test_cs13_over_stock_edit_rejected_cart_unchanged(env):
    _, _, cart_for = env
    cart = cart_for("R083")  # D009, P006 stock 1
    r = cart.set_quantity("P006", 8)
    assert r.outcome == EditOutcome.REJECTED
    assert r.quote.issues == [QuoteIssue.EXCEEDS_STOCK] and r.quote.max_feasible_quantity == 1
    assert r.cart.lines == [] and r.cart.version == 0


def test_cs03_out_of_stock_edit_rejected(env):
    _, _, cart_for = env
    r = cart_for("R059").set_quantity("P001", 5)  # D006 P001 = 0
    assert r.outcome == EditOutcome.REJECTED and QuoteIssue.OUT_OF_STOCK in r.quote.issues


def test_add_quantity_over_stock_rejected(env):
    _, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 20)
    r = cart.add_quantity("P001", 10)  # 30 > 26
    assert r.outcome == EditOutcome.REJECTED and r.cart.lines[0].quantity == 20


def test_empty_cart_cannot_be_summarised(env):
    _, _, cart_for = env
    assert cart_for("R063").prepare_summary().status == SummaryStatus.EMPTY_CART


def test_summary_refuses_line_made_infeasible_by_stock_change(env):
    conn, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 10)
    conn.execute("UPDATE distributor_inventory SET available_units = 4 "
                 "WHERE distributor_id='D007' AND sku_id='P001'")
    s = cart.prepare_summary()
    assert s.status == SummaryStatus.INFEASIBLE and s.problems[0].max_feasible_quantity == 4


# --------------------------------------------------------------------------- playback gating


def test_early_yes_during_playback_rejected(env):
    _, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 10)
    s = cart.prepare_summary()
    assert cart.confirm(s.utterance_id, "yes").outcome == ConfirmOutcome.SUMMARY_NOT_FINISHED


def test_interrupted_summary_cannot_be_confirmed(env):
    _, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 10)
    s = cart.prepare_summary()
    assert cart.playback_cancelled(s.utterance_id, s.generation).outcome == PlaybackOutcome.ACCEPTED
    late = cart.playback_finished(s.utterance_id, s.generation)  # delayed finish after cancel
    assert late.outcome == PlaybackOutcome.REJECTED
    assert cart.confirm(s.utterance_id, "yes").outcome == ConfirmOutcome.SUMMARY_INVALIDATED


def test_stale_generation_and_unknown_utterance_rejected(env):
    _, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 10)
    first = cart.prepare_summary()
    second = cart.prepare_summary()  # re-read supersedes the first
    assert cart.playback_finished(first.utterance_id, first.generation).outcome == PlaybackOutcome.REJECTED
    assert cart.playback_finished(second.utterance_id, first.generation).outcome == PlaybackOutcome.REJECTED
    assert cart.playback_finished("nope", 1).outcome == PlaybackOutcome.REJECTED
    assert cart.playback_finished(second.utterance_id, second.generation).outcome == PlaybackOutcome.ACCEPTED


def test_cs17_correction_after_readback_requires_new_summary(env):
    conn, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 10)
    old = read_back(cart)
    cart.set_quantity("P001", 12)  # "No, make it 12" then "yes" in the same turn
    assert cart.confirm(old.utterance_id, "yes").outcome == ConfirmOutcome.SUMMARY_INVALIDATED
    new = read_back(cart)
    result = cart.confirm(new.utterance_id, "yes")
    assert result.outcome == ConfirmOutcome.COMMITTED
    assert [(line.sku_id, line.quantity) for line in result.order.lines] == [("P001", 12)]
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1


def test_edit_during_playback_invalidates_summary(env):
    _, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 10)
    s = cart.prepare_summary()
    cart.set_quantity("P001", 11)
    assert cart.playback_finished(s.utterance_id, s.generation).outcome == PlaybackOutcome.REJECTED


def test_blank_assent_rejected(env):
    _, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 10)
    s = read_back(cart)
    assert cart.confirm(s.utterance_id, "   ").outcome != ConfirmOutcome.COMMITTED


# --------------------------------------------------------------------------- commit integrity


def test_repeated_confirmation_is_idempotent(env):
    conn, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 10)
    s = read_back(cart)
    first = cart.confirm(s.utterance_id, "yes")
    again = cart.confirm(s.utterance_id, "yes")  # retry after timeout
    assert again.outcome == ConfirmOutcome.ALREADY_COMMITTED
    assert again.order.order_id == first.order.order_id
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1
    assert stock(conn, "D007", "P001") == 16


def test_stock_depleted_between_summary_and_confirm(env):
    conn, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 10)
    s = read_back(cart)
    conn.execute("UPDATE distributor_inventory SET available_units = 3 "
                 "WHERE distributor_id='D007' AND sku_id='P001'")
    result = cart.confirm(s.utterance_id, "yes")
    assert result.outcome == ConfirmOutcome.STOCK_CHANGED
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    assert stock(conn, "D007", "P001") == 3
    # The old summary is dead even if stock comes back.
    conn.execute("UPDATE distributor_inventory SET available_units = 26 "
                 "WHERE distributor_id='D007' AND sku_id='P001'")
    assert cart.confirm(s.utterance_id, "yes").outcome == ConfirmOutcome.SUMMARY_INVALIDATED


def test_multi_line_commit_is_atomic(env):
    conn, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 5)
    cart.set_quantity("P014", 4)
    s = read_back(cart)
    conn.execute("UPDATE distributor_inventory SET available_units = 2 "
                 "WHERE distributor_id='D007' AND sku_id='P014'")
    assert cart.confirm(s.utterance_id, "yes").outcome == ConfirmOutcome.STOCK_CHANGED
    assert stock(conn, "D007", "P001") == 26  # first line's decrement rolled back


def test_price_change_blocks_commit(env):
    conn, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 5)
    s = read_back(cart)
    conn.execute("UPDATE products SET billing_price_paise = 18000 WHERE sku_id = 'P001'")
    assert cart.confirm(s.utterance_id, "yes").outcome == ConfirmOutcome.PRICE_CHANGED
    assert stock(conn, "D007", "P001") == 26


def test_two_retailers_cannot_oversell_shared_distributor_stock(env):
    conn, _, cart_for = env
    a = cart_for("R083")                 # D009, P006 stock 1
    b = cart_for("R084", inbound=True)   # also D009
    a.set_quantity("P006", 1)
    b.set_quantity("P006", 1)
    sa, sb = read_back(a), read_back(b)
    assert a.confirm(sa.utterance_id, "yes").outcome == ConfirmOutcome.COMMITTED
    assert b.confirm(sb.utterance_id, "yes").outcome == ConfirmOutcome.STOCK_CHANGED
    assert stock(conn, "D009", "P006") == 0


def test_order_record_matches_persisted_rows(env):
    conn, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 3)
    cart.set_quantity("P018", 2)
    s = read_back(cart)
    record = cart.confirm(s.utterance_id, "ji haan").order
    row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (record.order_id,)).fetchone()
    assert (row["retailer_id"], row["distributor_id"], row["total_paise"]) == \
        (record.retailer_id, record.distributor_id, record.total_paise) == ("R063", "D007", 3 * 17600 + 2 * 14800)
    db_lines = {(r["sku_id"], r["quantity"], r["line_total_paise"]) for r in conn.execute(
        "SELECT * FROM order_lines WHERE order_id = ?", (record.order_id,))}
    assert db_lines == {(line.sku_id, line.quantity, line.line_total_paise) for line in record.lines}
    assert row["assent_text"] == "ji haan" and row["summary_utterance_id"] == s.utterance_id
    assert [o.order_id for o in cart.my_orders()] == [record.order_id]


# --------------------------------------------------------------------------- access control


def test_cart_requires_verified_open_session(env):
    _, sessions, cart_for = env
    cart = cart_for("R063", verify=False)
    with pytest.raises(IdentityNotVerified):
        cart.set_quantity("P001", 1)
    sessions.confirm_identity(cart.session_id)
    cart.set_quantity("P001", 1)
    sessions.close(cart.session_id, "refused")
    with pytest.raises(SessionClosed):
        cart.prepare_summary()


def test_cart_service_has_no_identity_arguments():
    import inspect

    forbidden = {"retailer_id", "distributor_id", "session_id", "contact_id"}
    for name, fn in inspect.getmembers(CartService, inspect.isfunction):
        if not name.startswith("_"):
            assert not set(inspect.signature(fn).parameters) & forbidden, name


def test_summary_of_other_session_cannot_be_confirmed(env):
    conn, _, cart_for = env
    a, b = cart_for("R063"), cart_for("R002", inbound=True)
    a.set_quantity("P001", 2)
    s = read_back(a)
    assert b.confirm(s.utterance_id, "yes").outcome == ConfirmOutcome.NO_SUMMARY
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


# --------------------------------------------------------------------------- volume requests


def test_saffola_gold_ten_litres_default_and_alternatives(env):
    _, _, cart_for = env
    opts = volume_options(cart_for("R063"), "Saffola Gold", 10000)  # D007: P006=19, P007=70
    assert [(o.lines, o.total_paise, o.is_default) for o in opts] == [
        ([("P006", 10)], 168000, True),
        ([("P007", 2)], 164000, False),
        ([("P007", 1), ("P006", 5)], 166000, False),
    ]
    assert all(o.feasible for o in opts)


def test_volume_default_infeasible_when_one_litre_stock_short(env):
    _, _, cart_for = env
    opts = volume_options(cart_for("R083"), "Saffola Gold", 10000)  # D009: P006=1, P007=28
    assert opts[0].is_default and not opts[0].feasible
    assert any(o.lines == [("P007", 2)] and o.feasible for o in opts)
    assert volume_options(cart_for("R083"), "Saffola Gold", 2500) == []  # no exact combination


# --------------------------------------------------------------------------- distributor outbox


def test_outbox_written_atomically_and_matches_order(env, clock, tmp_path):
    import json

    from app.business.outbox import export_pending

    conn, _, cart_for = env
    cart = cart_for("R063")
    cart.set_quantity("P001", 10)
    bad = read_back(cart)
    conn.execute("UPDATE distributor_inventory SET available_units = 0 "
                 "WHERE distributor_id='D007' AND sku_id='P001'")
    assert cart.confirm(bad.utterance_id, "yes").outcome == ConfirmOutcome.STOCK_CHANGED
    assert conn.execute("SELECT COUNT(*) FROM distributor_outbox").fetchone()[0] == 0

    conn.execute("UPDATE distributor_inventory SET available_units = 26 "
                 "WHERE distributor_id='D007' AND sku_id='P001'")
    good = read_back(cart)
    order = cart.confirm(good.utterance_id, "yes").order

    out = tmp_path / "outbox.jsonl"
    assert export_pending(conn, clock, out) == 1
    assert export_pending(conn, clock, out) == 0  # exported once
    (line,) = out.read_text(encoding="utf-8").splitlines()
    assert json.loads(line) == json.loads(order.model_dump_json())
