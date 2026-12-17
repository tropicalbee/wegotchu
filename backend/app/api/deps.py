"""Application state: the open store actors and the per-run event records."""

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

from fastapi import Header, HTTPException, Request

from ..agents.graph_builder import PendingStore
from ..auth.tokens import Member, Unauthenticated
from ..config import MAX_FINISHED_RUNS
from ..explore import ExplorerGate, VizTickets
from ..notify import Notifier
from ..ratelimit import RateLimiter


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


class RunRegistry(dict):
    """Keep graph-backed finished runs bounded while preserving every active run."""

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        finished = [run_id for run_id, record in self.items() if record.finished]
        for run_id in finished[:-MAX_FINISHED_RUNS]:
            self.pop(run_id)


@dataclass
class AppState:
    settings: Any
    household: Any
    private: dict
    embedder: Any
    runs: dict[str, RunRecord] = field(default_factory=RunRegistry)
    tasks: set = field(default_factory=set)
    pending: PendingStore = field(default_factory=PendingStore)
    auth: Any = None
    auth_actor: Any = None
    notifier: Notifier = field(default_factory=Notifier)
    google: Any = None
    onboarding: Any = None
    budget: Any = None
    sources: Any = None
    limiter: RateLimiter = field(default_factory=RateLimiter)
    viz_tickets: VizTickets = field(default_factory=VizTickets)
    explorer: ExplorerGate = field(default_factory=ExplorerGate)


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


async def current_member(
    request: Request, authorization: str | None = Header(default=None)
) -> Member:
    state = get_state(request)
    parts = authorization.split() if authorization else []
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        member = await state.auth.authenticate(parts[1])
        request.state.member = member
        request.state.token = parts[1]
        return member
    except Unauthenticated as exc:
        raise HTTPException(
            status_code=401, detail=str(exc), headers={"WWW-Authenticate": "Bearer"}
        ) from None
