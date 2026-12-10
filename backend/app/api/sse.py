"""Server-sent events for a run: stored events replay first, then live ones."""

import json
from collections.abc import AsyncIterator

from sse_starlette.sse import EventSourceResponse

from .deps import RunRecord


async def _events(record: RunRecord) -> AsyncIterator[dict]:
    sent = 0
    while True:
        async with record.cond:
            await record.cond.wait_for(
                lambda seen=sent: seen < len(record.events) or record.finished
            )
            batch = record.events[sent:]
            sent = len(record.events)
            finished = record.finished
        for item in batch:
            yield {"event": item["event"], "data": json.dumps(item["data"])}
        if finished:
            return


def stream_response(record: RunRecord) -> EventSourceResponse:
    return EventSourceResponse(_events(record))
