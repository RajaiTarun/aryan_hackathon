"""One simulation clock for scheduling, elapsed days, callbacks and memory expiry.

Never use the real calendar for business logic: the workbook snapshot is 2026-11-20.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
DEFAULT_START = datetime(2026, 11, 20, 17, 0, tzinfo=IST)


class SimClock:
    def __init__(self, start: datetime = DEFAULT_START):
        self._now = self._require_aware(start)

    @staticmethod
    def _require_aware(value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("simulation clock requires a timezone-aware datetime")
        return value.astimezone(IST)

    def now(self) -> datetime:
        return self._now

    def today(self) -> date:
        return self._now.date()

    def set(self, value: datetime) -> None:
        self._now = self._require_aware(value)

    def advance(self, delta: timedelta) -> None:
        if delta < timedelta(0):
            raise ValueError("simulation clock cannot move backwards via advance()")
        self._now += delta

    def minutes_since_midnight(self) -> int:
        return self._now.hour * 60 + self._now.minute

    def iso(self) -> str:
        return self._now.isoformat(timespec="seconds")
