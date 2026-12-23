"""Tool-using coordinator and public run context."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import InitVar, dataclass, field
from datetime import date
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ..config import COORDINATOR_MAX_STEPS
from ..llm.client import CallBudgetExceeded, load_prompt
from ..planning.cascade import new_violations
from ..planning.models import Break, DisruptionMatch, RunResult
from ..planning.provenance import write_run
from .advocate import DependentAdvocate
from .coordinator_policy import guided_step
from .person import AgentReply, PersonAgent
from .tools import SCHEMAS, CoordinatorTools


async def _noop(event):
    pass


class AgentHandle:
    __slots__ = ("_handle",)

    def __init__(self, agent):
        self._handle = agent.handle

    async def handle(self, request):
        return await self._handle(request)


class OverruledHandle:
    def __init__(
        self,
        handle,
        household,
        person_id: str,
        commitments: set[str],
        reason: str | None = None,
    ):
        self._handle = handle
        self._reason = reason
        self._household = household
        self._person_id = person_id
        self._commitments = frozenset(commitments)

    async def handle(self, request):
        if request.commitment_id in self._commitments:
            people = await self._household.read(
                "MATCH (p:Person {id: $id}) RETURN p.name AS name LIMIT 1",
                {"id": self._person_id},
            )
            name = people[0]["name"] if people else self._person_id
            text = (
                f"{name} said no: {self._reason}" if self._reason else f"{name} said not this time."
            )
            return AgentReply(decision="REJECT", public_text=text)
        return await self._handle.handle(request)


@dataclass
class RunContext:
    household: Any
    private: InitVar[dict]
    embedder: Any
    llm: Any
    settings: Any
    log: Any
    emit: Callable[[dict], Awaitable[None]] = _noop
    overrules: dict[str, set[str]] = field(default_factory=dict)
    # Why each person said no, by person id; used in the forced answer's public text.
    overrule_reasons: dict[str, str] = field(default_factory=dict)
    # People with no agent of their own: they are never offered these commitments.
    excluded: dict[str, set[str]] = field(default_factory=dict)
    # The plan the sender picked, instead of matching the text.
    about: str | None = None
    # The match the request already made, so the message is read once.
    understood: DisruptionMatch | None = None
    agents: dict = field(init=False)

    def __post_init__(self, private):
        self.agents = {
            person: AgentHandle(PersonAgent(person, store, self.household, self.llm))
            for person, store in private.items()
        }
        for person, commitments in self.overrules.items():
            if person in self.agents:
                self.agents[person] = OverruledHandle(
                    self.agents[person],
                    self.household,
                    person,
                    commitments,
                    self.overrule_reasons.get(person),
                )


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)


class CoordinatorStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thought: str
    calls: list[ToolCall]


def _guided(ctx: RunContext) -> bool:
    """Live models follow the guided procedure unless COORDINATOR=llm; mock replays it through the LLM seam."""
    provider = getattr(ctx.llm, "provider", "mock")
    return provider != "mock" and getattr(ctx.settings, "coordinator", "guided") == "guided"


def _nothing_broke(tools, results: list[dict]) -> bool:
    """The match itself was traced and broke nothing, so there is nothing left to ask about."""
    return not tools.breaks and any(
        call["tool"] == "find_cascade"
        and call["ok"]
        and any(
            change.get("commitment_id") == tools.match.commitment_id
            for change in call["args"].get("changes", [])
        )
        for call in results
    )


async def run_graph_mode(
    ctx: RunContext, text: str, *, day: date = date(2026, 12, 15)
) -> RunResult:
    return (await run_graph(ctx, text, day=day))[0]


async def run_graph(
    ctx: RunContext,
    text: str,
    *,
    day: date = date(2026, 12, 15),
    run_id: str | None = None,
    status: str | None = None,
) -> tuple[RunResult, CoordinatorTools]:
    run_id = run_id or uuid4().hex
    dependents = await ctx.household.read("MATCH (d:Person {is_dependent: true}) RETURN d.id AS id")
    advocates = {r["id"]: DependentAdvocate(r["id"], ctx.household) for r in dependents}
    tools = CoordinatorTools(
        ctx.household, ctx.agents, advocates, ctx.embedder, ctx.llm, day, run_id, ctx.excluded
    )
    tools.about = ctx.about
    tools.understood = ctx.understood
    history = []
    schemas = {name: cls.model_json_schema() for name, cls in SCHEMAS.items()}
    for step_no in range(1, COORDINATOR_MAX_STEPS + 1):
        user = json.dumps(
            {
                "run_id": run_id,
                "disruption": text,
                "day": day.isoformat(),
                "tools": schemas,
                "history": history,
            },
            default=str,
        )
        try:
            if _guided(ctx):
                step = CoordinatorStep.model_validate(guided_step(user))
            else:
                step = await ctx.llm.complete_json(
                    purpose="coordinator_step",
                    system=load_prompt("coordinator_step"),
                    user=user,
                    schema=CoordinatorStep,
                    agent="coordinator",
                )
            tools.add_message(
                {
                    "from_agent": "coordinator",
                    "to_agent": "coordinator",
                    "kind": "info",
                    "public_text": step.thought,
                }
            )
            await ctx.emit({"type": "step", "step": step_no, "thought": step.thought})

            async def invoke(call, step_no=step_no):
                result = await tools.execute(call.tool, call.args)
                tools.add_message(
                    {
                        "from_agent": "coordinator",
                        "to_agent": "coordinator",
                        "kind": "info",
                        "public_text": json.dumps(result, default=str),
                        "tool": call.tool,
                        "args": call.args,
                        "step": step_no,
                        "ok": result["ok"],
                    }
                )
                await ctx.emit({"type": "tool", "step": step_no, "tool": call.tool, **result})
                return {"tool": call.tool, "args": call.args, **result}

            results = await asyncio.gather(*(invoke(call) for call in step.calls))
            history.append({"step": step_no, "thought": step.thought, "calls": results})
            if tools.finished or _nothing_broke(tools, results):
                break
        except CallBudgetExceeded as exc:
            tools.add_message(
                {
                    "from_agent": "coordinator",
                    "to_agent": "coordinator",
                    "kind": "info",
                    "public_text": str(exc),
                }
            )
            break
    if tools.match is None:
        raise RuntimeError("coordinator stopped before matching the disruption")
    # "Nothing else breaks" also has to hold for the rules, not only for the cascade.
    day = tools.day  # the event's own day, when the message named another
    if not tools.breaks and await new_violations(ctx.household, day, tools.trigger):
        tools.breaks = [
            Break(
                commitment_id=tools.match.commitment_id,
                person_id=tools.match.owner_id,
                hop=1,
                reason="rule_broken",
            )
        ]
    ranked = sorted(
        tools.plans,
        key=lambda p: (p.rejected_for is not None, not p.sandbox.valid, p.score.total, p.plan_id),
    )
    result = RunResult(
        run_id=run_id, mode="graph", match=tools.match, breaks=tools.breaks, plans=ranked[:3]
    )
    await write_run(
        ctx.household,
        result,
        text=text,
        trigger=tools.trigger,
        messages=tools.messages,
        plans=tools.plans,
        provider=ctx.llm.provider,
        model=ctx.llm.model,
        originals=tools.originals,
        trigger_version=tools.trigger_version,
        status=status,
    )
    await ctx.emit({"type": "plans", "plans": [p.model_dump(mode="json") for p in result.plans]})
    return result, tools
