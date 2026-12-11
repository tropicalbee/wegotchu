"""Ephemeral, member-scoped refresh hints; the graph remains the source of truth."""

import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager

Event = dict


class Notifier:
    def __init__(self):
        self._subscribers: dict[str, set[asyncio.Queue]] = {}

    def publish(self, person_ids: Iterable[str] | None, event: Event) -> None:
        targets = self._subscribers.keys() if person_ids is None else set(person_ids)
        for person in targets:
            for queue in self._subscribers.get(person, ()):
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(dict(event))

    @asynccontextmanager
    async def subscribe(self, person_id: str):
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
