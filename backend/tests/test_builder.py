import asyncio

import httpx
import pytest
from backend.app.config import Settings
from backend.app.main import create_app
from pydantic import ValidationError


def test_pending_only_returns_callers_proposals(tmp_path):
    from backend.tests.test_api import running
    from backend.tests.test_api import use_member as api_member

    async def scenario():
        async with running(tmp_path) as (app, client):
            await api_member(app, client, "ellie")
            response = await client.post("/builder/propose/ellie")
            assert response.status_code == 200
            proposals = response.json()["proposals"]
            assert proposals
            await api_member(app, client, "emma")
            foreign = (await client.get("/builder/pending")).json()
            assert foreign == {"emma": []}
            assert "ellie" not in foreign
            await api_member(app, client, "ellie")
            assert (await client.get("/builder/pending")).json() == {"ellie": proposals}

    asyncio.run(scenario())


@pytest.mark.parametrize("props", ["{}", {}])
def test_proposal_accepts_object_props(props):
    from backend.app.agents.graph_builder import Proposal

    proposal = Proposal(
        kind="FOR",
        from_id="pickup",
        to_id="sophie",
        props=props,
        confidence=0.9,
        reason="dependent",
    )
    assert proposal.props == {}


def test_proposal_accepts_json_flexibility():
    from backend.app.agents.graph_builder import Proposal

    proposal = Proposal(
        kind="flexibility",
        from_id="appointment",
        props='{"flexibility":"movable"}',
        confidence=0.9,
        reason="offered",
    )
    assert proposal.props == {"flexibility": "movable"}


@pytest.mark.parametrize("props", ["[1]", "not json", "null", '"text"'])
def test_proposal_rejects_non_object_props(props):
    from backend.app.agents.graph_builder import Proposal

    with pytest.raises(ValidationError):
        Proposal(
            kind="FOR",
            from_id="pickup",
            to_id="sophie",
            props=props,
            confidence=0.9,
            reason="dependent",
        )


@pytest.mark.parametrize(
    "kind,target,expected",
    [
        ("DEPENDS_ON", "sarah-meeting@wegotchu|2026-12-15", 403),
        ("FOR", "emma", 403),
        ("FOR", "sophie", 200),
        ("FOR", "ellie", 200),
        ("AT", "home", 200),
        ("REQUIRES", "william", 200),
    ],
)
def test_builder_targets_are_scoped(tmp_path, kind, target, expected):
    from backend.app.agents.graph_builder import Proposal
    from backend.tests.test_api import running
    from backend.tests.test_api import use_member as api_member

    async def scenario():
        async with running(tmp_path) as (app, client):
            await api_member(app, client, "ellie")
            state = app.state.wegotchu
            source = "ellie-appointment@wegotchu|2026-12-15"
            proposal = Proposal(
                kind=kind,
                from_id=source,
                to_id=target,
                props={"capability": "driver"} if kind == "REQUIRES" else {},
                confidence=1,
                reason="link",
            )
            state.pending.set("ellie", [proposal])
            query = f"MATCH (a:Commitment {{id: $source}})-[r:{kind}]->(b {{id: $target}}) RETURN count(r) AS n"
            params = {"source": source, "target": target}
            before = await state.household.read(query, params)
            response = await client.post(
                "/builder/confirm", json={"person_id": "ellie", "proposal_ids": ["p0"]}
            )
            assert response.status_code == expected, response.text
            after = await state.household.read(query, params)
            if expected == 403:
                assert after == before
            else:
                assert after == [{"n": 1}]

    asyncio.run(scenario())


async def use_member(app, client, person_id):
    code = await app.state.wegotchu.auth.create_invite(person_id)
    _, token = await app.state.wegotchu.auth.join(code)
    client.headers["Authorization"] = f"Bearer {token}"


def test_confirm_flexibility_stays_private_and_preserves_sealed_fields(tmp_path):
    async def scenario():
        from backend.tests.test_api import running

        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            own = await state.household.read(
                "MATCH (c:Commitment {uid: 'sarah-meeting@wegotchu'}) RETURN c.id AS id"
            )
            commitment_id = own[0]["id"]
            constraint_id = "sarah:sarah-meeting@wegotchu"
            before = await state.private["sarah"]._actor.read(
                "MATCH (c:Constraint {id: $id}) RETURN c.private_text AS text, c.alternatives_json AS alternatives",
                {"id": constraint_id},
            )
            assert before
            response = await client.post(
                "/builder/confirm",
                json={
                    "person_id": "sarah",
                    "proposal_ids": [],
                    "flexibility": {commitment_id: "droppable"},
                },
            )
            assert response.status_code == 200, response.text
            after = await state.private["sarah"]._actor.read(
                "MATCH (c:Constraint {id: $id}) RETURN c.private_text AS text, c.alternatives_json AS alternatives",
                {"id": constraint_id},
            )
            assert after == before
            private = await state.private["sarah"].read(
                "MATCH (c:Constraint {id: $id}) RETURN c.flexibility AS flexibility",
                {"id": constraint_id},
            )
            assert private == [{"flexibility": "droppable"}]
            household = await state.household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.flexibility AS flexibility",
                {"id": commitment_id},
            )
            assert household == [{"flexibility": None}]
            messages = await state.household.read("MATCH (m:Message) RETURN m.public_text AS text")
            assert messages == []
            foreign = await state.household.read(
                "MATCH (c:Commitment {owner_id: 'ellie'}) RETURN c.id AS id LIMIT 1"
            )
            denied = await client.post(
                "/builder/confirm",
                json={
                    "person_id": "sarah",
                    "proposal_ids": [],
                    "flexibility": {foreign[0]["id"]: "fixed"},
                },
            )
            assert denied.status_code == 422
            assert (
                await state.private["sarah"].read(
                    "MATCH (c:Constraint {id: $id}) RETURN c.flexibility AS flexibility",
                    {"id": constraint_id},
                )
            ) == private
            await state.household.flush()
            snapshot = (tmp_path / "data/household/graph.json").read_text(encoding="utf-8")
            assert "flexibility" not in snapshot and "droppable" not in snapshot

    asyncio.run(scenario())


def test_builder_import_and_privacy(tmp_path):
    async def scenario():
        app = create_app(
            Settings(
                data_dir=tmp_path / "data",
                imports_dir=tmp_path / "imports",
                embeddings="mock",
                llm_provider="mock",
                _env_file=None,
            )
        )
        async with app.router.lifespan_context(app):
            state = app.state.wegotchu
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await use_member(app, client, "emma")
                calendar = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:import-one\r\nDTSTART:20261215T090000Z\r\nDTEND:20261215T100000Z\r\nSUMMARY:New event\r\nLOCATION:Home\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nUID:import-two\r\nDTSTART:20261215T110000Z\r\nDTEND:20261215T120000Z\r\nSUMMARY:Another event\r\nLOCATION:Home\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
                for expected in (
                    {
                        "imported": 2,
                        "updated": 0,
                        "unknown_locations": [],
                        "removed": 0,
                        "all_day": 0,
                    },
                    {
                        "imported": 0,
                        "updated": 0,
                        "unknown_locations": [],
                        "removed": 0,
                        "all_day": 0,
                    },
                ):
                    response = await client.post(
                        "/household/import-ics",
                        data={"person_id": "emma"},
                        files={"file": ("events.ics", calendar)},
                    )
                    assert response.status_code == 200, response.text
                    assert response.json() == expected
                assert len(list(state.settings.imports_dir.glob("*.ics"))) == 2
                rows = await state.household.read(
                    "MATCH (p:Person {id:'emma'})-[:ATTENDS]->(c:Commitment) WHERE c.uid STARTS WITH 'import-' RETURN c.version AS version"
                )
                assert rows == [{"version": 1}, {"version": 1}]
                for person, content, status in [
                    ("nobody", calendar, 403),
                    ("emma", b"bad", 422),
                    ("emma", b"x" * (1024 * 1024 + 1), 413),
                ]:
                    response = await client.post(
                        "/household/import-ics",
                        data={"person_id": person},
                        files={"file": ("events.ics", content)},
                    )
                    assert response.status_code == status
                assert len(list(state.settings.imports_dir.glob("*.ics"))) == 2
                await use_member(app, client, "sarah")
                response = await client.post("/builder/propose/sarah")
                assert response.status_code == 200, response.text
                proposals = response.json()["proposals"]
                assert any(
                    p["kind"] == "REQUIRES" and p["props"]["capability"] == "driver"
                    for p in proposals
                )
                assert any(
                    p["kind"] == "flexibility" and p["props"]["flexibility"] == "fixed"
                    for p in proposals
                )
                assert "sarah" in (await client.get("/builder/pending")).json()
                response = await client.post(
                    "/builder/confirm",
                    json={"person_id": "sarah", "proposal_ids": [p["id"] for p in proposals]},
                )
                assert response.status_code == 200, response.text
                rows = await state.private["sarah"].read(
                    "MATCH (c:Constraint) RETURN c.commitment_uid AS uid, c.flexibility AS flexibility"
                )
                assert any(r["flexibility"] == "fixed" for r in rows)
                requirements = await state.household.read(
                    "MATCH (c:Commitment)-[r:REQUIRES]->(p:Person) "
                    "WHERE c.owner_id='sarah' RETURN r.capability AS capability, p.id AS person"
                )
                assert {"capability": "driver", "person": "sarah"} in requirements
                await state.household.flush()
                snapshot = (tmp_path / "data/household/graph.json").read_text("utf-8")
                assert "Constraint" not in snapshot and "flexibility" not in snapshot
                assert "ordinary recurring event" not in snapshot
                assert (
                    await client.post(
                        "/builder/confirm", json={"person_id": "sarah", "proposal_ids": ["p999"]}
                    )
                ).status_code == 404

    asyncio.run(scenario())


def test_import_matches_existing_locations_and_reports_unknown(tmp_path):
    def event(uid, hour, location):
        return (
            f"BEGIN:VEVENT\r\nUID:{uid}\r\nDTSTART:20261215T{hour:02d}0000Z\r\n"
            f"DTEND:20261215T{hour + 1:02d}0000Z\r\nSUMMARY:{uid}\r\nLOCATION:{location}\r\n"
            "END:VEVENT\r\n"
        )

    calendar = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
        + event("loc-one", 9, "school")
        + event("loc-two", 11, "Beach")
        + "END:VCALENDAR\r\n"
    ).encode()

    async def scenario():
        app = create_app(
            Settings(
                data_dir=tmp_path / "data",
                imports_dir=tmp_path / "imports",
                embeddings="mock",
                llm_provider="mock",
                _env_file=None,
            )
        )
        async with app.router.lifespan_context(app):
            state = app.state.wegotchu
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await use_member(app, client, "emma")
                response = await client.post(
                    "/household/import-ics",
                    data={"person_id": "emma"},
                    files={"file": ("events.ics", calendar)},
                )
                assert response.status_code == 200, response.text
                assert response.json()["unknown_locations"] == ["Beach"]
                rows = await state.household.read(
                    "MATCH (c:Commitment)-[:AT]->(l:Location) WHERE c.uid STARTS WITH 'loc-' "
                    "RETURN c.uid AS uid, l.id AS id ORDER BY c.uid"
                )
                assert rows[0] == {"uid": "loc-one", "id": "school"}
                assert rows[1]["id"].startswith("import-")
                assert await state.household.read(
                    "MATCH (l:Location) WHERE toLower(l.name) = 'school' RETURN l.id AS id"
                ) == [{"id": "school"}]

    asyncio.run(scenario())


def test_confirm_rejects_no_agent_and_foreign_commitments(tmp_path):
    async def scenario():
        from backend.app.agents.graph_builder import Proposal, confirm

        app = create_app(
            Settings(
                data_dir=tmp_path / "data", embeddings="mock", llm_provider="mock", _env_file=None
            )
        )
        async with app.router.lifespan_context(app):
            state = app.state.wegotchu
            before = await state.household.read("MATCH ()-[r]->() RETURN count(r) AS n")
            own = await state.household.read(
                "MATCH (c:Commitment {owner_id:'sophie'}) RETURN c.id AS id"
            )
            proposal = Proposal(
                kind="flexibility",
                from_id=own[0]["id"],
                props={"flexibility": "movable"},
                confidence=0.6,
                reason="secret",
            )
            with pytest.raises(ValueError):
                await confirm(state.household, None, [proposal], "sophie")
            assert await state.household.read("MATCH ()-[r]->() RETURN count(r) AS n") == before
            with pytest.raises(ValueError):
                await confirm(state.household, state.private["sarah"], [proposal], "sarah")

    asyncio.run(scenario())


def test_propose_filters_missing_ids(tmp_path):
    async def scenario():
        from backend.app.agents.graph_builder import propose
        from backend.app.llm.client import CallLog
        from backend.app.llm.mock import MockLLM

        class MissingLLM(MockLLM):
            async def complete_json(self, **kwargs):
                return kwargs["schema"].model_validate(
                    {
                        "proposals": [
                            {
                                "kind": "FOR",
                                "from_id": "absent",
                                "to_id": "sophie",
                                "confidence": 0.9,
                                "reason": "guess",
                            }
                        ]
                    }
                )

        app = create_app(
            Settings(
                data_dir=tmp_path / "data", embeddings="mock", llm_provider="mock", _env_file=None
            )
        )
        async with app.router.lifespan_context(app):
            assert (
                await propose(app.state.wegotchu.household, MissingLLM(CallLog(1)), "sarah") == []
            )

    asyncio.run(scenario())
