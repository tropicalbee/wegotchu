"""Thread-owned Relate connections for asynchronous callers.

Synchronous FastAPI handlers can call these async methods with
``anyio.from_thread.run``. Each submission is independent of the caller's loop.
"""

from __future__ import annotations

import asyncio
import os
import queue
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from pathlib import Path
from typing import Any, TypeVar

import relate

T = TypeVar("T")
LANE_NORMAL = 0
LANE_BACKGROUND = 1
_LANE_CLOSE = 2
_open_lock = threading.Lock()


class ReadOnlyViolation(ValueError):
    """A read or read-only store was asked to perform a write."""


class LimitRequired(ValueError):
    """An agent-facing or user-facing read did not end in a bounded LIMIT."""


_LIMIT_TAIL = re.compile(r"\blimit\s+(\d+)$", re.IGNORECASE)
_QUOTED = re.compile(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`[^`]*`""", re.DOTALL)
_COMMENT_OR_UNION = re.compile(r"//|/\*|\bunion\b", re.IGNORECASE)


def require_limit(cypher: str, max_rows: int) -> None:
    """Raise unless the statement ends in ``LIMIT n`` with 1 <= n <= max_rows.

    Relate builds every row inside ``execute``, so a row cap applied afterwards cannot
    bound the work; only a LIMIT in the query itself can.
    """
    if _COMMENT_OR_UNION.search(_QUOTED.sub("''", cypher)):
        # A comment can hide a LIMIT from the engine, and UNION limits only its last branch.
        raise LimitRequired(f"end the query with LIMIT n, n <= {max_rows}; no comments or UNION")
    tail = _LIMIT_TAIL.search(cypher.rstrip().rstrip(";").rstrip())
    if tail is None or not 1 <= int(tail.group(1)) <= max_rows:
        raise LimitRequired(f"end the query with LIMIT n, n <= {max_rows}")


class StoreClosed(RuntimeError):
    """The actor has been closed."""


class StoreBusy(RuntimeError):
    """A queued read waited longer than its ``queue_wait_ms`` and was dropped unrun."""


class GuardFailed(RuntimeError):
    """A transaction guard statement returned fewer rows than required."""


def run_with_retries(attempt: Callable[[], T], max_retries: int) -> T:
    """Retry only explicitly retryable failures, in addition to the first attempt."""
    if max_retries < 0:
        raise ValueError("max_retries must be nonnegative")
    for retry in range(max_retries + 1):
        try:
            return attempt()
        except Exception as exc:
            if not getattr(exc, "retryable", False) or retry == max_retries:
                raise
    raise AssertionError("unreachable")


class StoreActor:
    def __init__(
        self,
        path: str | os.PathLike,
        *,
        read_only: bool = False,
        statement_timeout_ms: int = 5000,
        max_retries: int = 3,
    ) -> None:
        if statement_timeout_ms <= 0 or max_retries < 0:
            raise ValueError("timeout must be positive and max_retries nonnegative")
        self.path = str(path)
        self.read_only = read_only
        self.statement_timeout_ms = statement_timeout_ms
        self.max_retries = max_retries
        self._lock = threading.Lock()
        # (lane, seq, action, future): lower lanes first, FIFO inside a lane.
        self._queue: queue.PriorityQueue = queue.PriorityQueue()
        self._seq = 0
        self._started: Future = Future()
        self._closing: Future | None = None
        self._thread: threading.Thread | None = None
        self._closed = False

    async def start(self) -> None:
        with self._lock:
            if self._closed:
                raise StoreClosed("store is closed")
            if self._thread is None:
                self._thread = threading.Thread(target=self._worker, daemon=True)
                self._thread.start()
            future = self._started
        await asyncio.shield(asyncio.wrap_future(future))

    def _worker(self) -> None:
        conn = None
        try:
            # Relate reads this process setting at open; serialize our opens and
            # restore it immediately so other application settings are preserved.
            with _open_lock:
                set_json = (
                    not self.read_only and self.path != ":memory:" and not Path(self.path).exists()
                )
                previous = os.environ.get("RELATE_SNAPSHOT_FORMAT")
                try:
                    if set_json:
                        os.environ["RELATE_SNAPSHOT_FORMAT"] = "json"
                    conn = relate.connect(self.path, read_only=self.read_only)
                finally:
                    if set_json:
                        if previous is None:
                            os.environ.pop("RELATE_SNAPSHOT_FORMAT", None)
                        else:
                            os.environ["RELATE_SNAPSHOT_FORMAT"] = previous
            conn.statement_timeout = self.statement_timeout_ms / 1000
        except Exception as exc:  # noqa: BLE001 - forward startup errors to the caller
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001 - preserve the original startup error
                    exc.add_note("Closing the connection after startup failure also failed.")
            self._started.set_exception(exc)
            return
        self._started.set_result(None)
        while True:
            _lane, _seq, action, future = self._queue.get()
            if action is None:
                try:
                    conn.close()
                except Exception as exc:  # noqa: BLE001 - forward close errors to the caller
                    future.set_exception(exc)
                else:
                    future.set_result(None)
                return
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(action(conn))
            except Exception as exc:  # noqa: BLE001 - forward command errors to the caller
                future.set_exception(exc)

    def _enqueue(self, lane: int, action: Callable | None, future: Future) -> None:
        # Caller holds self._lock, so the sequence number is taken in submission order.
        self._seq += 1
        self._queue.put((lane, self._seq, action, future))

    async def _submit(self, action: Callable, lane: int = LANE_NORMAL) -> Any:
        await self.start()
        future: Future = Future()
        with self._lock:
            if self._closed:
                raise StoreClosed("store is closed")
            self._enqueue(lane, action, future)
        return await asyncio.wrap_future(future)

    async def read(
        self,
        cypher: str,
        params: Mapping[str, Any] | None = None,
        *,
        limit: int | None = None,
        max_limit: int | None = None,
        timeout_ms: int | None = None,
        lane: int = LANE_NORMAL,
        queue_wait_ms: int | None = None,
    ) -> list[dict[str, Any]]:
        """Run a read-only statement.

        ``max_limit`` demands a trailing ``LIMIT n`` (n <= max_limit) after the read-only
        check; ``timeout_ms`` overrides the statement timeout for this call only. ``lane`` and
        ``queue_wait_ms`` are described on ``read_with``.
        """
        if limit is not None and limit < 0:
            raise ValueError("limit must be nonnegative")

        def rows_of(cursor: Any) -> list[dict[str, Any]]:
            rows = [row.data() for row in cursor.fetchall()]
            return rows if limit is None else rows[:limit]

        return await self.read_with(
            cypher,
            rows_of,
            params,
            max_limit=max_limit,
            timeout_ms=timeout_ms,
            lane=lane,
            queue_wait_ms=queue_wait_ms,
        )

    async def read_with(
        self,
        cypher: str,
        handler: Callable[[Any], T],
        params: Mapping[str, Any] | None = None,
        *,
        max_limit: int | None = None,
        timeout_ms: int | None = None,
        lane: int = LANE_NORMAL,
        queue_wait_ms: int | None = None,
    ) -> T:
        """Run a read-only statement and give its live cursor to ``handler``.

        The guards are the same as ``read``. ``handler`` runs on the store's own thread,
        so it can see graph entities (labels, relationship types) that ``Row.data()``
        flattens to property maps. It must return plain data, never the cursor.

        ``lane=LANE_BACKGROUND`` lets every normal command queued behind or ahead of it run
        first (no preemption: a statement already running finishes or times out).
        ``queue_wait_ms`` makes the worker raise ``StoreBusy``, without running anything,
        when the command waited that long in the queue.
        """
        if timeout_ms is not None and timeout_ms <= 0:
            raise ValueError("timeout must be positive")
        if queue_wait_ms is not None and queue_wait_ms <= 0:
            raise ValueError("queue wait must be positive")
        queued_at = time.monotonic()
        parameters = dict(params) if params is not None else None

        def action(conn: Any) -> T:
            if queue_wait_ms is not None and (time.monotonic() - queued_at) * 1000 > queue_wait_ms:
                raise StoreBusy("the store is busy")
            if conn.classify(cypher, parameters).query_type != "r":
                raise ReadOnlyViolation("read requires a read-only Cypher statement")
            if max_limit is not None:
                require_limit(cypher, max_limit)
            if timeout_ms is not None:
                conn.statement_timeout = timeout_ms / 1000
            try:
                return handler(conn.execute(cypher, parameters))
            finally:
                if timeout_ms is not None:
                    conn.statement_timeout = self.statement_timeout_ms / 1000

        return await self._submit(action, lane)

    async def write(self, cypher: str, params: Mapping[str, Any] | None = None) -> str | None:
        return await self.transaction([(cypher, params)])

    async def transaction(
        self,
        statements: Sequence[tuple[str, Mapping[str, Any] | None]],
        *,
        guards: Mapping[int, int] | None = None,
    ) -> str | None:
        """Run statements in one transaction.

        ``guards`` maps a statement index to the minimum row count it must return;
        a lower count rolls everything back and raises ``GuardFailed``.
        """
        required = dict(guards) if guards else {}
        commands = [
            (cypher, dict(params) if params is not None else None) for cypher, params in statements
        ]

        def action(conn: Any) -> str | None:
            if self.read_only:
                raise ReadOnlyViolation("store is read-only")

            def attempt() -> str | None:
                conn.autocommit = False
                try:
                    for index, (cypher, params) in enumerate(commands):
                        cursor = conn.execute(cypher, params)
                        if index in required:
                            found = len(cursor.fetchall())
                            if found < required[index]:
                                raise GuardFailed(
                                    f"statement {index} returned {found} rows, "
                                    f"expected at least {required[index]}"
                                )
                    bookmark = conn.commit()
                except Exception as exc:
                    try:
                        conn.rollback()
                    except Exception:  # noqa: BLE001 - retain the original transaction error
                        exc.add_note("Transaction rollback also failed.")
                    try:
                        conn.autocommit = True
                    except Exception:  # noqa: BLE001 - retain the original transaction error
                        exc.add_note("Restoring autocommit also failed.")
                    raise
                conn.autocommit = True
                return bookmark

            return run_with_retries(attempt, self.max_retries)

        return await self._submit(action)

    async def flush(self) -> None:
        await self._submit(lambda conn: None if self.read_only else conn.flush())

    async def close(self) -> None:
        with self._lock:
            if self._closing is not None:
                future = self._closing
            elif self._closed:
                return
            else:
                self._closed = True
                if self._thread is None:
                    return
                future = self._closing = Future()
                self._enqueue(_LANE_CLOSE, None, future)
        try:
            await asyncio.shield(asyncio.wrap_future(self._started))
        except Exception:  # noqa: BLE001 - failed startup leaves no worker to close
            # A failed open has no connection or worker left to close.
            if not future.done():
                future.set_result(None)
            return
        await asyncio.shield(asyncio.wrap_future(future))
