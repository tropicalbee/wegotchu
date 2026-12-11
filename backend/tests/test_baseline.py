import asyncio
import pathlib
from datetime import date, datetime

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
    prefix = "DISRUPTION: late\nBROKEN: pickup\nBROKEN_OWNER: Owner\nPEOPLE: z9=Zoe, a1=Alice\nCALENDAR:\n"
    zoe_first = prefix + "09:00  Zoe  Meeting\n10:00  Alice  Meeting"
    alice_first = prefix + "09:00  Alice  Meeting\n10:00  Zoe  Meeting"
    assert baseline_choice(zoe_first) == "z9"
    assert baseline_choice(alice_first) == "a1"


def expected_person(flat: str, names: dict[str, str], owner: str) -> str:
    counts: dict[str, int] = {}
    for line in flat.splitlines():
        person = line.split("  ")[1]
        counts[person] = counts.get(person, 0) + 1
    candidates = [n for n in counts if n != owner]
    return min(candidates, key=lambda n: counts[n])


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
            assert busy == "10:00-11:00  William  Busy"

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
            names = {
                r["id"]: r["name"]
                for r in await demo.household.read(
                    "MATCH (p:Person) RETURN p.id AS id, p.name AS name"
                )
            }
            ids = {v: k for k, v in names.items()}
            expected = ids[expected_person(flat, ids, "Sarah")]
            plan = result.plans[0]
            assert result.mode == "baseline" and len(result.plans) == 1
            assert plan.changes[0].to_person_id == expected == "william"
            assert not plan.sandbox.valid and plan.rejected_for == "invalid"
            violations = {(v.rule, v.message) for v in plan.sandbox.violations}
            assert any(rule == "double_booking" and "Ellie" in msg for rule, msg in violations)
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
                response.covered_by = "sarah"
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
