"""Application state: the open store actors and the per-run event records."""

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException, Request

from ..agents.graph_builder import PendingStore


@dataclass
class RunRecord:
    """Events of one API run, kept so a late subscriber can replay them."""

    run_id: str
    events: list[dict] = field(default_factory=list)
    finished: bool = False
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    baseline_run_id: str | None = None

    async def publish(self, event: str, data: dict[str, Any], *, finish: bool = False) -> None:
        async with self.cond:
            self.events.append({"event": event, "data": json.loads(json.dumps(data, default=str))})
            if finish:
                self.finished = True
            self.cond.notify_all()


@dataclass
class AppState:
    settings: Any
    household: Any
    private: dict
    embedder: Any
    runs: dict[str, RunRecord] = field(default_factory=dict)
    tasks: set = field(default_factory=set)
    pending: PendingStore = field(default_factory=PendingStore)


def get_state(request: Request) -> AppState:
    state = getattr(request.app.state, "wegotchu", None)
    if state is None:
        raise HTTPException(status_code=503, detail="application is not started")
    return state


def get_record(state: AppState, run_id: str) -> RunRecord:
    record = state.runs.get(run_id)
    if record is None:
        raise HTTPException(status_code=404, detail="unknown run")
    return record
