"""Contact policy defaults and callback-time resolution (plan V5 §8.1).

The numbers are configurable prototype assumptions, not Marico operational policy.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.clock import SimClock


@dataclass(frozen=True)
class ContactPolicy:
    max_attempts_24h: int = 1          # unrequested outbound attempts per rolling 24 hours
    max_attempts_7d: int = 2           # ... per rolling 7 days
    refusal_cooldown: timedelta = timedelta(days=7)
    recent_order_quiet: timedelta = timedelta(days=3)  # no unrequested sales call after an order
    # Preferred languages the AI voice path is verified for. Others go to the human queue.
    # Update from the measured language matrix; English switching happens within a call.
    ai_languages: frozenset[str] = field(default_factory=lambda: frozenset({"Hindi"}))
    callback_overdue_after: timedelta = timedelta(hours=2)
    latest_same_day_callback_hour: int = 21  # do not propose same-day callbacks after 21:00


DEFAULT_POLICY = ContactPolicy()


class CallbackRequest(BaseModel):
    """Structured form of what the retailer said; produced by the interpreter, never free text.

    Hours are 24-hour clock values already disambiguated (e.g. '5 baje' in a business call
    -> 17). ``qualifier='after'`` means 'after H o'clock'.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")
    day: Literal["today", "tomorrow"] | None = None
    hour: int | None = None
    minute: int = 0
    qualifier: Literal["at", "after"] = "at"
    in_minutes: int | None = None  # 'call me in 2 hours' -> 120


def _round_up(dt: datetime, minutes: int = 15) -> datetime:
    dt = dt.replace(second=0, microsecond=0)
    excess = dt.minute % minutes
    return dt if excess == 0 else dt + timedelta(minutes=minutes - excess)


def propose_callback_times(clock: SimClock, request: CallbackRequest,
                           policy: ContactPolicy = DEFAULT_POLICY) -> list[datetime]:
    """Concrete future IST times to read back for confirmation (0, 1 or 2 options).

    Never returns a past time. 'After 5 PM' said at or after 17:00 is ambiguous, so both
    'today at the next hour' and 'tomorrow at 17:00' are offered (plan V5 §8.1, CS02).
    """
    now = clock.now()
    if request.in_minutes is not None:
        if request.in_minutes <= 0:
            return []
        return [_round_up(now + timedelta(minutes=request.in_minutes))]
    if request.hour is None or not (0 <= request.hour <= 23) or not (0 <= request.minute <= 59):
        return []

    today = now.replace(hour=request.hour, minute=request.minute, second=0, microsecond=0)
    tomorrow = today + timedelta(days=1)

    if request.day == "today":
        if request.qualifier == "after" and today <= now:
            nxt = _next_hour(now)
            return [nxt] if nxt.date() == now.date() and nxt.hour <= policy.latest_same_day_callback_hour else []
        return [today] if today > now else []
    if request.day == "tomorrow":
        return [tomorrow]

    if request.qualifier == "after":
        if today > now:
            return [today]
        nxt = _next_hour(now)
        options = []
        if nxt.date() == now.date() and nxt.hour <= policy.latest_same_day_callback_hour:
            options.append(nxt)
        options.append(tomorrow)
        return options
    return [today] if today > now else [tomorrow]


def _next_hour(now: datetime) -> datetime:
    """The next full hour strictly after ``now`` (17:00 -> 18:00, 17:20 -> 18:00)."""
    return now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)


def urgency_ratio(days_since_order: int, cadence_days: int) -> float:
    if cadence_days <= 0:
        return math.inf
    return days_since_order / cadence_days
