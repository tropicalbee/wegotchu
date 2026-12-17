"""A household's daily LLM call allowance, counted on its own calendar day."""

import asyncio
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from threading import Lock
from zoneinfo import ZoneInfo

from .client import CallBudgetExceeded

SPENT_TEXT = "today's AI budget is used up; it resets at midnight"


class DailyBudgetSpent(CallBudgetExceeded):
    """The household has used every call it may make today."""


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DailyBudget:
    """Counts calls per household-local day; a limit of 0 counts but never blocks.

    ``take`` is synchronous and thread-safe, so a ``CallLog`` can call it from any
    worker. The count survives restarts through ``persist`` and ``load``, which use a
    ``UsageDay`` node in ``store`` (a crash can lose the calls of one unfinished
    operation at most). ``zone`` is a callable because the household timezone is
    chosen after the process starts.
    """

    def __init__(
        self,
        store,
        limit: int,
        zone: Callable[[], ZoneInfo],
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        if limit < 0:
            raise ValueError("limit must be nonnegative")
        self.limit = limit
        self.now = now
        self._store = store
        self._zone = zone
        self._lock = Lock()
        self._persist_lock = asyncio.Lock()
        self._day: date | None = None
        self._used = 0
        self._persisted: tuple[date, int] | None = None

    def _today(self) -> date:
        return self.now().astimezone(self._zone()).date()

    def _roll(self) -> date:
        """Start a new count on a new local day. The caller holds the lock."""
        today = self._today()
        if today != self._day:
            self._day, self._used = today, 0
        return today

    def take(self) -> None:
        with self._lock:
            self._roll()
            if self.limit and self._used >= self.limit:
                raise DailyBudgetSpent(SPENT_TEXT)
            self._used += 1

    def ensure_available(self) -> None:
        """Refuse before any work when today's allowance is already gone."""
        with self._lock:
            self._roll()
            if self.limit and self._used >= self.limit:
                raise DailyBudgetSpent(SPENT_TEXT)

    def status(self) -> dict:
        with self._lock:
            today = self._roll()
            used = self._used
        midnight = datetime.combine(today + timedelta(days=1), time.min, tzinfo=self._zone())
        return {"used": used, "limit": self.limit, "resets_at": midnight.isoformat()}

    async def load(self) -> None:
        if self._store is None:
            return
        today = self._today()
        rows = await self._store.read(
            "MATCH (u:UsageDay {day: $day}) RETURN u.used AS used", {"day": today.isoformat()}
        )
        used = int(rows[0]["used"]) if rows else 0
        with self._lock:
            self._day, self._used = today, used
            self._persisted = (today, used)

    async def persist(self) -> None:
        if self._store is None:
            return
        # One writer at a time, so an older count can never land after a newer one.
        async with self._persist_lock:
            with self._lock:
                if self._day is None:
                    return
                snapshot = (self._day, self._used)
            if snapshot == self._persisted:
                return
            await self._store.write(
                "MERGE (u:UsageDay {day: $day}) SET u.used = $used",
                {"day": snapshot[0].isoformat(), "used": snapshot[1]},
            )
            self._persisted = snapshot
