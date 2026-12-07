"""Step 4: callback-time resolution, outcome records, eligibility and call ranking."""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta

import pytest

from app.business.catalogue import Catalogue
from app.business.errors import CallNotPermitted, NotFound
from app.business.orders import CartService
from app.business.outcomes import InvalidOutcome, OutcomeService
from app.business.sessions import SessionManager
from app.clock import IST, SimClock
from app.scheduling.policy import CallbackRequest, ContactPolicy, propose_callback_times
from app.scheduling.scheduler import Reason, Route, Scheduler


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=IST)


# --------------------------------------------------------------------------- callback times


@pytest.mark.parametrize(("now", "request_", "expected"), [
    # CS02 at the 17:00 demo clock: "after 5 PM" is ambiguous -> two options to confirm
    (at(20, 17), CallbackRequest(hour=17, qualifier="after"), [at(20, 18), at(21, 17)]),
    (at(20, 15), CallbackRequest(hour=17, qualifier="after"), [at(20, 17)]),
    (at(20, 21, 30), CallbackRequest(hour=17, qualifier="after"), [at(21, 17)]),
    (at(20, 17), CallbackRequest(hour=18), [at(20, 18)]),
    (at(20, 17), CallbackRequest(hour=10), [at(21, 10)]),
    (at(20, 17), CallbackRequest(day="today", hour=9), []),          # never a past time
    (at(20, 17), CallbackRequest(day="tomorrow", hour=11, minute=30), [at(21, 11, 30)]),
    (at(20, 17), CallbackRequest(in_minutes=120), [at(20, 19)]),
    (at(20, 17, 7), CallbackRequest(in_minutes=30), [at(20, 17, 45)]),
    (at(20, 17), CallbackRequest(day="today", hour=17, qualifier="after"), [at(20, 18)]),
    (at(20, 17), CallbackRequest(hour=25), []),
    (at(20, 17), CallbackRequest(), []),
])
def test_propose_callback_times(now, request_, expected):
    assert propose_callback_times(SimClock(now), request_) == expected


# --------------------------------------------------------------------------- fixtures


@pytest.fixture
def env(db_conn, clock):
    catalogue = Catalogue(db_conn)
    sessions = SessionManager(db_conn, clock)
    scheduler = Scheduler(db_conn, clock)

    def call(retailer_id: str) -> OutcomeService:
        ctx = scheduler.start_call(retailer_id, sessions)
        sessions.confirm_identity(ctx.session_id)
        return OutcomeService(db_conn, clock, catalogue, ctx.session_id)

    return db_conn, clock, catalogue, sessions, scheduler, call


# --------------------------------------------------------------------------- CS02 callbacks


def test_cs02_busy_callback_then_due_callback_call(env):
    conn, clock, _, sessions, scheduler, call = env
    svc = call("R063")
    (option,) = [t for t in propose_callback_times(clock, CallbackRequest(day="today", hour=18))]
    cb = svc.record_callback(option, "busy, call after 5")
    sessions.close(svc.session_id, "callback_scheduled")
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0  # no order pushed

    pending = scheduler.evaluate("R063")
    assert pending.route == Route.WAIT and pending.reasons == [Reason.CALLBACK_PENDING]

    clock.set(at(20, 18))
    due = scheduler.evaluate("R063")
    assert due.route == Route.AI_OUTBOUND and due.callback_id == cb.callback_id
    assert scheduler.plan().queue[0].retailer_id == "R063"  # due callbacks rank first

    ctx = scheduler.start_call("R063", sessions)  # allowed despite the 24h attempt limit
    row = conn.execute("SELECT status, fulfilled_session_id FROM callbacks WHERE callback_id = ?",
                       (cb.callback_id,)).fetchone()
    assert tuple(row) == ("completed", ctx.session_id)
    sessions.close(ctx.session_id, "no_order")
    after = scheduler.evaluate("R063")
    assert after.route == Route.WAIT and Reason.DAILY_ATTEMPT_LIMIT in after.reasons


def test_agreed_callback_overrides_calling_window(env):
    _, clock, _, sessions, scheduler, call = env
    svc = call("R063")  # window 17:00-19:00
    svc.record_callback(at(21, 10, 30))
    sessions.close(svc.session_id, "callback_scheduled")
    clock.set(at(21, 10, 30))
    decision = scheduler.evaluate("R063")
    assert decision.route == Route.AI_OUTBOUND and decision.reasons == [Reason.CALLBACK_DUE]


def test_overdue_callback_flagged(env):
    _, clock, _, sessions, scheduler, call = env
    svc = call("R063")
    svc.record_callback(at(20, 18))
    sessions.close(svc.session_id, "callback_scheduled")
    clock.set(at(20, 21))
    assert Reason.CALLBACK_OVERDUE in scheduler.evaluate("R063").reasons


@pytest.mark.parametrize("when", [at(20, 16), at(20, 17), datetime(2026, 11, 21, 10), at(30, 10) + timedelta(days=30)])
def test_invalid_callback_times_rejected(env, when):
    *_, call = env
    with pytest.raises(InvalidOutcome):
        call("R063").record_callback(when)


def test_new_callback_supersedes_pending(env):
    conn, *_, call = env
    svc = call("R063")
    first = svc.record_callback(at(20, 18))
    second = svc.record_callback(at(21, 17))
    assert second.superseded == [first.callback_id]
    statuses = dict(conn.execute("SELECT callback_id, status FROM callbacks").fetchall())
    assert statuses == {first.callback_id: "superseded", second.callback_id: "pending"}


# --------------------------------------------------------------------------- CS16 do-not-call


def test_cs16_do_not_call_persists_and_cancels_callbacks(env):
    conn, clock, catalogue, sessions, scheduler, call = env
    svc = call("R063")
    cb = svc.record_callback(at(20, 18))
    svc.update_do_not_call()
    sessions.close(svc.session_id, "do_not_call")
    assert conn.execute("SELECT status FROM callbacks WHERE callback_id = ?",
                        (cb.callback_id,)).fetchone()[0] == "cancelled"
    clock.set(at(20, 18))
    decision = scheduler.evaluate("R063")
    assert decision.route == Route.BLOCKED and decision.reasons == [Reason.DO_NOT_CALL]
    with pytest.raises(CallNotPermitted):
        scheduler.start_call("R063", sessions)
    with pytest.raises(CallNotPermitted):
        sessions.start_outbound("TEST-0063", callback_id=cb.callback_id)


def test_do_not_call_honoured_before_identity_verification(env):
    conn, clock, catalogue, sessions, scheduler, _ = env
    ctx = scheduler.start_call("R063", sessions)  # not verified
    OutcomeService(conn, clock, catalogue, ctx.session_id).update_do_not_call()
    assert scheduler.evaluate("R063").route == Route.BLOCKED


def test_callback_cannot_be_scheduled_for_dnc_retailer(env):
    *_, call = env
    svc = call("R063")
    svc.update_do_not_call()
    with pytest.raises(InvalidOutcome):
        svc.record_callback(at(20, 18))


# --------------------------------------------------------------------------- CS06 / CS10 / CS19


def test_cs06_complaint_ticket_routes_to_human_first(env):
    conn, _, _, _, scheduler, call = env
    ticket = call("R063").record_complaint("wrong_quantity", "Last order arrived with wrong quantity")
    assert ticket.ticket_id == "CMP-0001"
    row = conn.execute("SELECT category, status FROM complaints").fetchone()
    assert tuple(row) == ("wrong_quantity", "open")
    decision = scheduler.evaluate("R063")
    assert decision.route == Route.HUMAN_QUEUE and decision.reasons == [Reason.OPEN_COMPLAINT]


def test_complaint_validation(env):
    conn, clock, catalogue, sessions, scheduler, call = env
    svc = call("R063")
    with pytest.raises(InvalidOutcome):
        svc.record_complaint("angry", "x")
    with pytest.raises(InvalidOutcome):
        svc.record_complaint("other", "   ")
    # An order belonging to another retailer cannot be referenced.
    other = CartService(conn, clock, catalogue, sessions.start_inbound("TEST-0002").session_id)
    other.set_quantity("P002", 1)
    s = other.prepare_summary()
    other.playback_finished(s.utterance_id, s.generation)
    order_id = other.confirm(s.utterance_id, "yes").order.order_id
    with pytest.raises(NotFound):
        svc.record_complaint("other", "about that order", related_order_id=order_id)


def test_cs10_escalation_ticket(env):
    conn, *_, call = env
    ticket = call("R063").record_escalation("human_request", "Retailer asked for a sales representative")
    assert ticket.ticket_id == "ESC-0001"
    assert conn.execute("SELECT reason, status FROM escalations").fetchone()[:] == ("human_request", "open")
    with pytest.raises(InvalidOutcome):
        call("R083").record_escalation("bored", "x")


def test_cs19_insight_recorded_without_order(env):
    conn, *_, call = env
    svc = call("R063")
    svc.record_insight("competitor_promotion", "  Competitor   offering 10% off coconut oil  ", sku_id="P001")
    row = conn.execute("SELECT kind, sku_id, text FROM insights").fetchone()
    assert tuple(row) == ("competitor_promotion", "P001", "Competitor offering 10% off coconut oil")
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    with pytest.raises(InvalidOutcome):
        svc.record_insight("gossip", "x")


def test_free_text_is_bounded(env):
    conn, *_, call = env
    call("R063").record_insight("other", "x" * 5000)
    assert len(conn.execute("SELECT text FROM insights").fetchone()[0]) == 500


# --------------------------------------------------------------------------- contact limits


def test_refusal_cooldown_seven_days(env):
    _, clock, _, sessions, scheduler, call = env
    svc = call("R063")
    sessions.close(svc.session_id, "refused")
    clock.set(at(26, 17))
    assert Reason.REFUSAL_COOLDOWN in scheduler.evaluate("R063").reasons
    clock.set(at(27, 17, 1))
    assert scheduler.evaluate("R063").route == Route.AI_OUTBOUND


def test_attempt_limits_daily_and_weekly(env):
    _, clock, _, sessions, scheduler, call = env
    sessions.close(call("R063").session_id, "no_answer")
    assert Reason.DAILY_ATTEMPT_LIMIT in scheduler.evaluate("R063").reasons
    clock.set(at(21, 17, 1))
    sessions.close(call("R063").session_id, "no_answer")
    clock.set(at(22, 17, 2))
    decision = scheduler.evaluate("R063")
    assert decision.reasons == [Reason.WEEKLY_ATTEMPT_LIMIT]
    clock.set(at(27, 17, 2))
    assert scheduler.evaluate("R063").route == Route.AI_OUTBOUND


def test_recent_order_quiet_period_and_recency_reset(env):
    conn, clock, catalogue, sessions, scheduler, _ = env
    cart = CartService(conn, clock, catalogue, sessions.start_inbound("TEST-0063").session_id)
    cart.set_quantity("P001", 2)
    s = cart.prepare_summary()
    cart.playback_finished(s.utterance_id, s.generation)
    cart.confirm(s.utterance_id, "yes")
    decision = scheduler.evaluate("R063")
    assert decision.reasons == [Reason.RECENT_ORDER] and decision.days_since_order == 0
    clock.set(at(23, 17, 1))
    assert scheduler.evaluate("R063").route == Route.AI_OUTBOUND  # inbound is not an attempt


def test_unsupported_language_goes_to_human_queue(env):
    conn, clock, *_ = env
    rid = conn.execute("SELECT r.retailer_id FROM retailers r JOIN retailer_preferences p USING "
                       "(retailer_id) WHERE r.preferred_language = 'Tamil' AND p.window_start_min = 1020 "
                       "AND p.do_not_call = 0 ORDER BY r.retailer_id LIMIT 1").fetchone()[0]
    assert Scheduler(conn, clock).evaluate(rid).route == Route.HUMAN_QUEUE
    with_tamil = Scheduler(conn, clock, ContactPolicy(ai_languages=frozenset({"Hindi", "Tamil"})))
    assert with_tamil.evaluate(rid).route == Route.AI_OUTBOUND


def test_outside_window_blocks_start_call_and_is_audited(env):
    conn, clock, _, sessions, scheduler, _ = env
    clock.set(at(20, 10))
    with pytest.raises(CallNotPermitted):
        scheduler.start_call("R063", sessions)
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    assert "outside_window" in conn.execute(
        "SELECT detail FROM audit_events WHERE kind = 'call_blocked'").fetchone()[0]


# --------------------------------------------------------------------------- whole plan


def test_call_plan_at_demo_clock(env):
    conn, _, _, _, scheduler, _ = env
    plan = scheduler.plan()
    assert sorted(e.retailer_id for e in plan.queue) == \
        ["R002", "R019", "R042", "R059", "R062", "R063", "R083", "R084"]
    assert sorted(e.retailer_id for e in plan.blocked) == ["R001", "R025", "R082"]
    assert len(plan.human_queue) == 69 and len(plan.waiting) == 20
    keys = [(-e.urgency, -e.days_since_order, e.retailer_id) for e in plan.queue]
    assert keys == sorted(keys)
    for e in plan.queue:  # urgency is retailer-level: most recent order of any SKU / cadence
        days = conn.execute("SELECT MIN(source_days_since) FROM purchase_history WHERE retailer_id = ?",
                            (e.retailer_id,)).fetchone()[0]
        assert e.days_since_order == days and str(days) in e.explanation


def test_plan_is_deterministic(env):
    *_, scheduler, _ = env
    assert scheduler.plan() == scheduler.plan()


def test_session_outcomes_validated(env):
    *_, sessions, _, call = env
    with pytest.raises(ValueError):
        sessions.close(call("R063").session_id, "happy")


def test_outcome_service_has_no_identity_arguments():
    forbidden = {"retailer_id", "distributor_id", "session_id", "contact_id"}
    for name, fn in inspect.getmembers(OutcomeService, inspect.isfunction):
        if not name.startswith("_"):
            assert not set(inspect.signature(fn).parameters) & forbidden, name
