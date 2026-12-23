"""Ephemeral, member-scoped refresh hints; the graph remains the source of truth."""

import asyncio
import logging
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager

from .config import MAX_EVENT_STREAMS_PER_MEMBER

Event = dict
log = logging.getLogger(__name__)


class TooManyStreams(RuntimeError):
    """The member already holds the most open event streams allowed."""


class Notifier:
    def __init__(self, max_per_member: int | None = None):
        # Resolved here, not in the signature, so a test can change the module constant.
        self.max_per_member = (
            MAX_EVENT_STREAMS_PER_MEMBER if max_per_member is None else max_per_member
        )
        self._subscribers: dict[str, set[asyncio.Queue]] = {}
        # Web Push for closed apps; None in demo sandboxes, which send nothing.
        self.push = None

    def publish(self, person_ids: Iterable[str] | None, event: Event) -> None:
        if person_ids is not None:
            person_ids = set(person_ids)
        targets = self._subscribers.keys() if person_ids is None else person_ids
        for person in targets:
            for queue in self._subscribers.get(person, ()):
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(dict(event))
        if self.push is not None and person_ids is not None:
            try:
                self.push.send(person_ids, event["kind"])
            except Exception as err:  # noqa: BLE001 - a push never fails the action
                log.warning("push failed (%s)", type(err).__name__)

    def end(self, person_id: str) -> None:
        """End this person's open streams now; a device still signed in reconnects."""
        for queue in self._subscribers.get(person_id, ()):
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait(None)

    def open_streams(self, person_id: str) -> int:
        return len(self._subscribers.get(person_id, ()))

    @asynccontextmanager
    async def subscribe(self, person_id: str):
        if self.open_streams(person_id) >= self.max_per_member:
            raise TooManyStreams(person_id)
        queue = asyncio.Queue(maxsize=100)
        self._subscribers.setdefault(person_id, set()).add(queue)

        async def events() -> AsyncIterator[Event]:
            while (event := await queue.get()) is not None:
                yield event

        try:
            yield events()
        finally:
            subscribers = self._subscribers[person_id]
            subscribers.remove(queue)
            if not subscribers:
                del self._subscribers[person_id]
