import asyncio
import pathlib
from datetime import date, datetime

import pytest
import yaml
from backend.app.agents import baseline as baseline_module
from backend.app.agents.baseline import flat_calendar_text, load_day_rows, run_baseline
from backend.app.ingest.seed import load_seed
from backend.app.llm.mock import MockLLM, baseline_choice
from backend.app.planning.sandbox import snapshot_subgraph

DAY = date(2026, 12, 15)
DEMO = "Sarah's weekly sync is running till 18:30"
TIMES = "MATCH (c:Commitment) WHERE c.owner_id IN ['william', 'ellie'] RETURN c.id AS id, c.start AS start, c.end AS end, c.version AS version ORDER BY c.id"


def test_mock_baseline_ties_follow_calendar_appearance():
    prefix = "DISRUPTION: late\nBROKEN: pickup\nBROKEN_TIME: 12:00-13:00\nBROKEN_OWNER: Owner\nPEOPLE: z9=Zoe, a1=Alice\nCALENDAR:\n"
    zoe_first = prefix + "09:00-10:00  Zoe  Meeting\n10:00-11:00  Alice  Meeting"
    alice_first = prefix + "09:00-10:00  Alice  Meeting\n10:00-11:00  Zoe  Meeting"
    assert baseline_choice(zoe_first) == "z9"
    assert baseline_choice(alice_first) == "a1"
    more_zoe = zoe_first + "\n14:00-15:00  Zoe  Meeting"
    assert baseline_choice(more_zoe) == "a1"
    alice_owner = more_zoe.replace("BROKEN_OWNER: Owner", "BROKEN_OWNER: Alice")
    assert baseline_choice(alice_owner) == "z9"


def test_flat_text_has_lines_and_no_relationships(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            flat = flat_calendar_text(
                await load_day_rows(demo.household, DAY),
                person_order={"sophie": 0, "william": 1, "ellie": 2, "sarah": 3, "emma": 4},
            )
            assert "Clinic appointment" in flat and "Drive Ellie to appointment" in flat
            assert "Sophie school pickup" in flat and "@School" in flat
            lines = flat.splitlines()
            by_person = {}
            for line in lines:
                person = line.split("  ")[1]
                by_person.setdefault(person, []).append(line.split("  ")[0])
            assert list(by_person) == ["Sophie", "William", "Ellie", "Sarah", "Emma"]
            assert all(times == sorted(times) for times in by_person.values())
            for word in ("REQUIRES", "DEPENDS", "driver", "can_drive", "ledger"):
                assert word not in flat
            busy = flat_calendar_text(
                [
                    {
                        "start": "2026-12-15T10:00:00-08:00",
                        "end": "2026-12-15T11:00:00-08:00",
                        "person": "William",
                        "title": "Secret",
                        "location": "Office",
                        "visibility": "busy_only",
                    }
                ]
            )
            assert busy.startswith("10:00-11:00  William  Busy") and "Secret" not in busy

    asyncio.run(scenario())


def test_baseline_run_breaks_and_graph_run_does_not(seed_demo, seed_dir):
    async def scenario():
        async with seed_demo() as demo:
            assert demo.result.plans[0].sandbox.valid
            before = await demo.household.read(TIMES)
            rows = await load_day_rows(demo.household, DAY)
            people = yaml.safe_load((seed_dir / "household.yaml").read_text("utf-8"))["people"]
            order = {person["id"]: index for index, person in enumerate(people)}
            flat = flat_calendar_text(rows, person_order=order)
            result = await run_baseline(demo.ctx, DEMO)
            assert await demo.household.read(TIMES) == before
            plan = result.plans[0]
            assert result.mode == "baseline" and len(result.plans) == 1
            assert len(plan.changes) == 1 and plan.changes[0].kind == "reassign"
            assert plan.changes[0].to_person_id == "william"
            assert not plan.sandbox.valid and plan.rejected_for == "invalid"
            violations = {(v.rule, v.message) for v in plan.sandbox.violations}
            assert any(rule == "double_booking" and "Ellie" in msg for rule, msg in violations)
            assert any(rule == "unattended_dependent" for rule, _ in violations)
            runs = await demo.household.read(
                "MATCH (r:Run {id: $id, mode: 'baseline', llm_provider: 'mock'})-[:PROPOSED]->"
                "(p:Plan {valid: false})-[:VIOLATES]->(v:Violation) RETURN v.rule AS rule",
                {"id": result.run_id},
            )
            assert runs and all(r["rule"] for r in runs)
            prompts = demo.ctx.log.prompts("baseline")
            assert len(prompts) == 1 and flat in prompts[0]
            seed = load_seed(seed_dir)
            secrets = [
                text
                for data in seed.private.values()
                for text in (
                    [c.private_text for c in data.constraints]
                    + [p.text for p in data.preferences]
                    + [x.text for x in data.limits]
                )
            ]
            assert secrets
            assert all(s not in prompts[0] for s in secrets)
            for word in ("REQUIRES", "CARES_FOR"):
                assert word not in prompts[0]

    asyncio.run(scenario())


def test_baseline_never_hard_codes_failure(seed_demo, monkeypatch):
    """A different choice by the LLM gives a different validator outcome."""

    class Picks:
        provider, model = "mock", "mock-1"

        def __init__(self, inner):
            self.inner = inner

        async def complete_json(self, **kwargs):
            response = await self.inner.complete_json(**kwargs)
            if kwargs["purpose"] == "baseline_plan":
                response.changes[0].to_person_id = "sarah"
            return response

    async def scenario():
        async with seed_demo() as demo:
            demo.ctx.llm = Picks(MockLLM(demo.ctx.log))
            calm = await snapshot_subgraph(
                demo.household, DAY, ["sarah", "william", "sophie", "ellie", "emma"]
            )
            seen = []
            real = baseline_module.validate_plan_async

            async def spy(subgraph, changes, flexibility, **kwargs):
                seen.append(subgraph)
                return await real(subgraph, changes, flexibility, **kwargs)

            monkeypatch.setattr(baseline_module, "validate_plan_async", spy)
            result = await run_baseline(demo.ctx, DEMO)
            assert result.plans[0].changes[0].to_person_id == "sarah"
            rules = {v.rule: v.message for v in result.plans[0].sandbox.violations}
            assert "Weekly sync" in rules["double_booking"]
            assert "unattended_dependent" in rules
            # The real validator ran against the disrupted world: the meeting ends 18:30.
            (validated,) = seen
            sync = next(c for c in validated.commitments if c["title"] == "Weekly sync")
            assert datetime.fromisoformat(str(sync["end"])).strftime("%H:%M") == "18:30"
            calm_result = await real(calm, result.plans[0].changes, {})
            assert calm_result.valid, calm_result.violations

    asyncio.run(scenario())


def test_baseline_orders_people_from_the_store_not_the_seed_file(seed_demo, monkeypatch):
    async def scenario():
        async with seed_demo() as demo:
            real_read_text = pathlib.Path.read_text

            def refuse(self, *args, **kwargs):
                if self.name == "household.yaml":
                    raise OSError("seed file unreadable")
                return real_read_text(self, *args, **kwargs)

            monkeypatch.setattr(pathlib.Path, "read_text", refuse)
            result = await run_baseline(demo.ctx, DEMO)
            assert result.plans[0].changes[0].to_person_id == "william"

    asyncio.run(scenario())


def test_baseline_accepts_a_name_or_an_id_but_not_a_stranger():
    import pytest
    from backend.app.agents.baseline import person_id

    names = {"emma": "Emma", "william": "William"}
    assert person_id("emma", names) == "emma"
    assert person_id("Emma", names) == "emma"
    assert person_id(" william ", names) == "william"
    with pytest.raises(ValueError, match="unknown person"):
        person_id("Grandpa", names)


def test_baseline_accepts_move_and_validates_in_sandbox(seed_demo, monkeypatch):
    from backend.app.planning.models import PlanChange

    class MoveLLM:
        def __init__(self, delegate):
            self.delegate = delegate
            self.provider, self.model = delegate.provider, delegate.model

        async def complete_json(self, **kwargs):
            if kwargs["purpose"] == "baseline_plan":
                return kwargs["schema"].model_validate(
                    {
                        "changes": [
                            {
                                "kind": "move",
                                "commitment_id": self.commitment_id,
                                "new_start": "2026-12-15T16:30:00-08:00",
                                "new_end": "2026-12-15T17:30:00-08:00",
                            }
                        ],
                        "explanation": "Move it.",
                    }
                )
            return await self.delegate.complete_json(**kwargs)

    async def scenario():
        async with seed_demo() as demo:
            llm = MoveLLM(demo.ctx.llm)
            rows = await load_day_rows(demo.household, DAY)
            llm.commitment_id = next(r["id"] for r in rows if r["title"] == "Clinic appointment")
            demo.ctx.llm = llm
            real = baseline_module.validate_plan_async
            seen = []

            async def spy(subgraph, changes, flexibility, **kwargs):
                seen.extend(changes)
                return await real(subgraph, changes, flexibility, **kwargs)

            monkeypatch.setattr(baseline_module, "validate_plan_async", spy)
            plan = (await run_baseline(demo.ctx, DEMO)).plans[0]
            assert isinstance(seen[0], PlanChange) and seen[0].kind == "move"
            assert plan.changes[0].commitment_id == llm.commitment_id
            assert any(
                "flexibility unknown to a flat calendar" in v.message
                for v in plan.sandbox.violations
            )
            informed = (
                await run_baseline(demo.ctx, DEMO, flexibility={llm.commitment_id: "movable"})
            ).plans[0]
            assert informed.score.valid
            assert all("flexibility unknown" not in v.message for v in informed.sandbox.violations)

    asyncio.run(scenario())


def test_baseline_unknown_commitment_is_invalid(seed_demo):
    class UnknownLLM:
        def __init__(self, delegate):
            self.delegate = delegate
            self.provider, self.model = delegate.provider, delegate.model

        async def complete_json(self, **kwargs):
            if kwargs["purpose"] == "baseline_plan":
                return kwargs["schema"].model_validate(
                    {
                        "changes": [{"kind": "drop", "commitment_id": "missing-id"}],
                        "explanation": "Drop it.",
                    }
                )
            return await self.delegate.complete_json(**kwargs)

    async def scenario():
        async with seed_demo() as demo:
            demo.ctx.llm = UnknownLLM(demo.ctx.llm)
            plan = (await run_baseline(demo.ctx, DEMO)).plans[0]
            assert not plan.sandbox.valid and plan.rejected_for == "invalid"
            assert any("missing-id" in v.message for v in plan.sandbox.violations)

    asyncio.run(scenario())


class Answers:
    """The practice model, with a fixed answer from the plain assistant."""

    def __init__(self, delegate, changes):
        self.delegate, self.changes = delegate, changes
        self.provider, self.model = delegate.provider, delegate.model

    async def complete_json(self, **kwargs):
        if kwargs["purpose"] == "baseline_plan":
            return kwargs["schema"].model_validate({"changes": self.changes, "explanation": "x"})
        return await self.delegate.complete_json(**kwargs)


@pytest.mark.parametrize(
    "text, title, change",
    [
        ("Emma's gym is cancelled", "Gym", {"kind": "drop"}),
        # The offset is a guess: the assistant only sees clock times.
        (
            "Sophie's school pickup is moved to 17:00",
            "Sophie school pickup",
            {
                "kind": "move",
                "new_start": "2026-12-15T17:00:00Z",
                "new_end": "2026-12-15T17:15:00Z",
            },
        ),
    ],
)
def test_repeating_what_the_family_said_is_no_mistake(seed_demo, text, title, change):
    async def scenario():
        async with seed_demo() as demo:
            rows = await load_day_rows(demo.household, DAY)
            cid = next(r["id"] for r in rows if r["title"] == title)
            demo.ctx.llm = Answers(demo.ctx.llm, [{**change, "commitment_id": cid}])
            assert (await run_baseline(demo.ctx, text)).plans == []

    asyncio.run(scenario())


def test_the_assistants_times_are_the_familys_clock(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            rows = await load_day_rows(demo.household, DAY)
            gym = next(r["id"] for r in rows if r["title"] == "Gym")
            move = {
                "kind": "move",
                "commitment_id": gym,
                "new_start": "2026-12-15T19:00:00Z",
                "new_end": "2026-12-15T20:00:00-05:00",
            }
            demo.ctx.llm = Answers(demo.ctx.llm, [move])
            (plan,) = (await run_baseline(demo.ctx, DEMO)).plans
            assert plan.changes[0].new_start.isoformat() == "2026-12-15T19:00:00-08:00"
            assert plan.changes[0].new_end.isoformat() == "2026-12-15T20:00:00-08:00"

    asyncio.run(scenario())
