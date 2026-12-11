"""Person prompts contain only context relevant to the requested commitment."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from backend.tests.test_person_agent import ScriptedLLM, make_agent, request


def sections(prompt):
    return {
        name: json.loads(value)
        for name, value in (part.split("\n", 1) for part in prompt.split("## ")[1:])
    }


def run(coro):
    return asyncio.run(coro)


def test_filters_commitments_and_constraints(household_store, seed_dir, tmp_path):
    async def scenario():
        llm = ScriptedLLM({"decision": "ACCEPT", "public_text": "Yes."})
        agent, private, household = await make_agent(household_store, seed_dir, tmp_path, llm)
        try:
            await household.write(
                "UNWIND $rows AS row CREATE (c:Commitment) SET c = row "
                "SET c.start = datetime(row.start), c.end = datetime(row.end)",
                {
                    "rows": [
                        {
                            "uid": "far",
                            "id": "far",
                            "owner_id": "ellie",
                            "title": "Far away",
                            "start": "2026-12-15T11:00:00-08:00",
                            "end": "2026-12-15T11:30:00-08:00",
                        },
                        {
                            "uid": "tomorrow",
                            "id": "tomorrow",
                            "owner_id": "ellie",
                            "title": "Next day",
                            "start": "2026-12-16T17:00:00-08:00",
                            "end": "2026-12-16T18:00:00-08:00",
                        },
                    ]
                },
            )
            await private.write(
                "UNWIND $rows AS row CREATE (c:Constraint) SET c = row",
                {
                    "rows": [
                        {
                            "commitment_uid": uid,
                            "flexibility": "fixed",
                            "alternatives_json": "[]",
                            "private_text": private.seal(secret),
                        }
                        for uid, secret in [("far", "Far secret"), ("tomorrow", "Tomorrow secret")]
                    ]
                },
            )
            await agent.handle(request())
            prompt = llm.calls[0]["user"]
            assert "Far away" not in prompt and "Next day" not in prompt
            assert "Far secret" not in prompt and "Tomorrow secret" not in prompt
            assert "The clinic offered an appointment" in prompt
        finally:
            await private.close()
            await household.close()

    run(scenario())


def test_preferences_and_limits_are_bounded(household_store, seed_dir, tmp_path):
    async def scenario():
        llm = ScriptedLLM({"decision": "ACCEPT", "public_text": "Yes."})
        agent, private, household = await make_agent(household_store, seed_dir, tmp_path, llm)
        try:
            await private.write(
                "UNWIND $rows AS row CREATE (p:Preference) SET p = row",
                {
                    "rows": [
                        {
                            "id": f"pref-{i:02}",
                            "weight": i + 10,
                            "text": private.seal(f"preference {i}"),
                        }
                        for i in range(15)
                    ]
                },
            )
            await private.write(
                "UNWIND $rows AS row CREATE (l:Limit) SET l = row",
                {
                    "rows": [
                        {"id": f"limit-{i:02}", "kind": "test", "text": private.seal(f"limit {i}")}
                        for i in range(15)
                    ]
                },
            )
            await agent.handle(request())
            data = sections(llm.calls[0]["user"])
            assert [p["weight"] for p in data["preferences"]] == list(range(24, 14, -1))
            assert [p["id"] for p in data["limits"]] == ["ellie-limit-1"] + [
                f"limit-{i:02}" for i in range(9)
            ]
        finally:
            await private.close()
            await household.close()

    run(scenario())


def test_only_five_newest_memories(household_store, seed_dir, tmp_path):
    async def scenario():
        llm = ScriptedLLM({"decision": "ACCEPT", "public_text": "Yes."})
        agent, private, household = await make_agent(household_store, seed_dir, tmp_path, llm)
        try:
            now = datetime.now(UTC)
            await private.write(
                "CREATE (m:Memory {text: $text, ts: datetime($ts)})",
                {"text": private.seal("old memory"), "ts": (now - timedelta(days=29)).isoformat()},
            )
            await agent.handle(request())
            assert sections(llm.calls[-1]["user"])["memories"] == []
            await private.write(
                "UNWIND $rows AS row CREATE (m:Memory {text: row.text, ts: datetime(row.ts)})",
                {
                    "rows": [
                        {
                            "text": private.seal(f"memory {i}"),
                            "ts": (now - timedelta(days=i)).isoformat(),
                        }
                        for i in range(8)
                    ]
                },
            )
            await agent.handle(request())
            assert [m["text"] for m in sections(llm.calls[-1]["user"])["memories"]] == [
                f"memory {i}" for i in range(5)
            ]
        finally:
            await private.close()
            await household.close()

    run(scenario())


def test_seed_prompt_smaller_than_old_queries(household_store, seed_dir, tmp_path):
    async def scenario():
        llm = ScriptedLLM({"decision": "ACCEPT", "public_text": "Yes."})
        agent, private, household = await make_agent(household_store, seed_dir, tmp_path, llm)
        try:
            req = request()
            constraints = await private.read(
                "MATCH (c:Constraint) RETURN c.commitment_uid AS commitment_uid, c.flexibility AS flexibility, c.alternatives_json AS alternatives_json, c.private_text AS private_text",
                limit=50,
            )
            preferences = await private.read(
                "MATCH (p:Preference) RETURN p.id AS id, p.text AS text, p.weight AS weight",
                limit=50,
            )
            limits = await private.read(
                "MATCH (l:Limit) RETURN l.id AS id, l.text AS text, l.kind AS kind", limit=50
            )
            memories = await private.read(
                "MATCH (m:Memory) WHERE m.ts >= datetime($cutoff) RETURN m.ts AS ts, m.text AS text ORDER BY m.ts",
                {"cutoff": (datetime.now(UTC) - timedelta(days=28)).isoformat()},
                limit=50,
            )
            for row in memories:
                row["ts"] = (
                    row["ts"].isoformat() if hasattr(row["ts"], "isoformat") else str(row["ts"])
                )
            commitments = await household.read(
                "MATCH (c:Commitment {owner_id: $person_id}) OPTIONAL MATCH (c)-[:AT]->(l:Location) RETURN c.uid AS uid, c.id AS id, c.title AS title, c.start AS start, c.end AS end, l.name AS location",
                {"person_id": "ellie"},
                limit=50,
            )
            for row in commitments:
                for field in ("start", "end"):
                    value = row[field]
                    row[field] = value.isoformat() if hasattr(value, "isoformat") else str(value)
            parts = ["PERSON_ID: ellie"]
            for name, value in (
                ("request", req.model_dump(mode="json")),
                ("commitments", commitments),
                ("constraints", constraints),
                ("preferences", preferences),
                ("limits", limits),
                ("memories", memories),
            ):
                parts.append(f"## {name}\n{json.dumps(value, ensure_ascii=False)}")
            before = len("\n".join(parts))
            await agent.handle(req)
            after = len(llm.calls[0]["user"])
            print(f"seed prompt characters: before={before} after={after}")
            assert after < before
        finally:
            await private.close()
            await household.close()

    run(scenario())


def test_unknown_commitment_fails_before_llm(household_store, seed_dir, tmp_path):
    async def scenario():
        llm = ScriptedLLM({"decision": "ACCEPT", "public_text": "Yes."})
        agent, private, household = await make_agent(household_store, seed_dir, tmp_path, llm)
        try:
            req = request().model_copy(update={"commitment_id": "missing"})
            with pytest.raises(ValueError, match="^unknown commitment$"):
                await agent.handle(req)
            assert llm.calls == []
        finally:
            await private.close()
            await household.close()

    run(scenario())


def test_own_asked_commitment_survives_limit_and_reads_are_fresh(
    household_store, seed_dir, tmp_path
):
    class CountingStore:
        def __init__(self, store):
            self.store = store
            self.reads = 0

        async def read(self, *args, **kwargs):
            self.reads += 1
            return await self.store.read(*args, **kwargs)

    async def scenario():
        llm = ScriptedLLM({"decision": "ACCEPT", "public_text": "Yes."})
        agent, private, household = await make_agent(household_store, seed_dir, tmp_path, llm)
        try:
            # Insert enough nearby rows to fill the cap before the requested appointment.
            await household.write(
                "UNWIND $rows AS row CREATE (c:Commitment) SET c = row "
                "SET c.start = datetime(row.start), c.end = datetime(row.end)",
                {
                    "rows": [
                        {
                            "uid": f"extra-{i}",
                            "id": f"extra-{i}",
                            "owner_id": "ellie",
                            "title": f"Extra {i}",
                            "start": "2026-12-15T17:00:00-08:00",
                            "end": "2026-12-15T18:00:00-08:00",
                        }
                        for i in range(55)
                    ]
                },
            )
            await household.write(
                "CREATE (c:Commitment {uid: 'asked-own', id: 'asked-own', "
                "owner_id: 'ellie', title: 'Asked own', "
                "start: datetime('2026-12-15T17:00:00-08:00'), "
                "end: datetime('2026-12-15T18:00:00-08:00')})"
            )
            await private.write(
                "CREATE (c:Constraint {commitment_uid: 'asked-own', flexibility: 'fixed', "
                "alternatives_json: '[]', private_text: $text})",
                {"text": private.seal("asked own secret")},
            )
            public, secret = CountingStore(household), CountingStore(private)
            agent._household, agent._private = public, secret
            req = request().model_copy(update={"commitment_id": "asked-own"})
            await agent.handle(req)
            data = sections(llm.calls[-1]["user"])
            assert len(data["commitments"]) == 50
            assert any(c["id"] == req.commitment_id for c in data["commitments"])
            assert any(c["commitment_uid"] == "asked-own" for c in data["constraints"])
            assert public.reads + secret.reads == 6
            await private.write(
                "CREATE (p:Preference {id: 'fresh', weight: 999, text: $text})",
                {"text": private.seal("fresh context")},
            )
            await agent.handle(req)
            assert "fresh context" in llm.calls[-1]["user"]
            assert public.reads + secret.reads == 12 and len(llm.calls) == 2
        finally:
            await private.close()
            await household.close()

    run(scenario())
