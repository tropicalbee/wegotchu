"""Ephemeral, member-scoped refresh hints; the graph remains the source of truth."""

import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager

from .config import MAX_EVENT_STREAMS_PER_MEMBER

Event = dict


class TooManyStreams(RuntimeError):
    """The member already holds the most open event streams allowed."""


class Notifier:
    def __init__(self, max_per_member: int | None = None):
        # Resolved here, not in the signature, so a test can change the module constant.
        self.max_per_member = (
            MAX_EVENT_STREAMS_PER_MEMBER if max_per_member is None else max_per_member
        )
        self._subscribers: dict[str, set[asyncio.Queue]] = {}

    def publish(self, person_ids: Iterable[str] | None, event: Event) -> None:
        targets = self._subscribers.keys() if person_ids is None else set(person_ids)
        for person in targets:
            for queue in self._subscribers.get(person, ()):
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(dict(event))

    def open_streams(self, person_id: str) -> int:
        return len(self._subscribers.get(person_id, ()))

    @asynccontextmanager
    async def subscribe(self, person_id: str):
        if self.open_streams(person_id) >= self.max_per_member:
            raise TooManyStreams(person_id)
        queue = asyncio.Queue(maxsize=100)
        self._subscribers.setdefault(person_id, set()).add(queue)

        async def events() -> AsyncIterator[Event]:
            while True:
                yield await queue.get()

        try:
            yield events()
        finally:
            subscribers = self._subscribers[person_id]
            subscribers.remove(queue)
            if not subscribers:
                del self._subscribers[person_id]
