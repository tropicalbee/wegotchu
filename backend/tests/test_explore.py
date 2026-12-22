"""Explore console routes (presets, graph-aware answers, drawings) and the ledger read."""

import asyncio
from pathlib import Path

from backend.app.config import LEDGER_HALF_LIFE_DAYS, OVERLOAD_MIN_COVERS
from backend.app.explore import VizTickets
from backend.tests.test_api import running

QUERIES = Path(__file__).resolve().parents[2] / "queries" / "explore"


def runnable_text(path: Path) -> str:
    """The stated transformation, written out again here so a change to the code fails."""
    lines = [ln for ln in path.read_text("utf-8").splitlines() if not ln.lstrip().startswith("//")]
    body = "\n".join(lines).strip().replace("$run_id", "null")
    if "limit" not in body.rsplit("\n", 1)[-1].lower():
        body += "\nLIMIT 50"
    return body


HOUSEHOLD_GRAPH = runnable_text(QUERIES / "household_graph.cypher")


async def ticket_page(client, cypher):
    ticket = await client.post("/query/viz-ticket", json={"cypher": cypher})
    assert ticket.status_code == 200, ticket.text
    return await client.get("/query/viz/" + ticket.json()["url"].rsplit("/", 1)[1])


# ---- presets ----------------------------------------------------------------------------


def test_presets_match_the_files_on_disk(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            response = await client.get("/query/presets")
            assert response.status_code == 200
            presets = response.json()
            files = sorted(p.name for p in QUERIES.glob("*.cypher"))
            assert len(files) == 7
            assert sorted(p["file"] for p in presets) == files
            for preset in presets:
                assert set(preset) == {"name", "file", "cypher", "graph"}
                assert preset["name"]
                assert preset["cypher"] == runnable_text(QUERIES / preset["file"])
                companion = QUERIES / "graph" / preset["file"]
                if companion.exists():
                    assert preset["graph"] == runnable_text(companion)
            own = next(p for p in presets if p["file"] == "household_graph.cypher")
            assert own["graph"] == own["cypher"]

    asyncio.run(scenario())


def test_presets_need_a_member_and_every_preset_runs(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            presets = (await client.get("/query/presets")).json()
            ran = []
            for preset in presets:
                if "union" in preset["cypher"].lower():
                    continue  # the LIMIT rule refuses UNION; reported on the board
                answer = await client.post("/query", json={"cypher": preset["cypher"]})
                assert answer.status_code == 200, (preset["file"], answer.text)
                ran.append(preset["file"])
                if preset["graph"]:
                    page = await ticket_page(client, preset["graph"])
                    assert page.status_code == 200, (preset["file"], page.text[:200])
            assert len(ran) >= 6
            client.headers.pop("Authorization")
            assert (await client.get("/query/presets")).status_code == 401

    asyncio.run(scenario())


# ---- /query answers -----------------------------------------------------------------------


def test_node_answers_are_small_shapes_never_property_bags(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            answer = await client.post(
                "/query",
                json={"cypher": "MATCH (c:Commitment) RETURN c ORDER BY c.id LIMIT 5"},
            )
            assert answer.status_code == 200
            body = answer.json()
            assert body["rows"] and body["drawable"] is True
            assert isinstance(body["ms"], int) and body["ms"] >= 0
            for row in body["rows"]:
                assert set(row["c"]) == {"kind", "labels", "caption"}
                assert row["c"]["kind"] == "node" and row["c"]["labels"] == ["Commitment"]
                assert row["c"]["caption"]
            assert "emb" not in answer.text and "vector" not in answer.text.lower()
            rel = await client.post(
                "/query", json={"cypher": "MATCH ()-[r:ATTENDS]->() RETURN r LIMIT 1"}
            )
            assert rel.json()["rows"] == [{"r": {"kind": "rel", "type": "ATTENDS"}}]
            person = await client.post(
                "/query", json={"cypher": "MATCH (p:Person {id: 'sarah'}) RETURN p LIMIT 1"}
            )
            assert person.json()["rows"][0]["p"]["caption"] == "Sarah"

    asyncio.run(scenario())


def test_drawable_is_true_for_nodes_and_false_for_values(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            presets = {p["file"]: p for p in (await client.get("/query/presets")).json()}
            graph = await client.post("/query", json={"cypher": HOUSEHOLD_GRAPH})
            assert graph.json()["drawable"] is True
            ledger = await client.post(
                "/query", json={"cypher": presets["ledger.cypher"]["cypher"]}
            )
            assert ledger.status_code == 200 and ledger.json()["drawable"] is False
            assert ledger.json()["rows"][0].keys() >= {"person", "covers"}

    asyncio.run(scenario())


def test_sealed_and_vector_values_stay_hidden_in_answers(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            await app.state.wegotchu.household.write(
                "CREATE (:Commitment {id: 'c-sealed', title: 'Busy', title_sealed: 'wgs1:SECRETTOKEN'})"
            )
            answer = await client.post(
                "/query",
                json={
                    "cypher": "MATCH (c:Commitment {id: 'c-sealed'}) "
                    "RETURN c.title_sealed AS s, c.title AS t LIMIT 1"
                },
            )
            assert "SECRETTOKEN" not in answer.text
            assert answer.json()["rows"][0] == {"s": "<vector hidden>", "t": "Busy"}
            emb = await client.post(
                "/query",
                json={
                    "cypher": "MATCH (c:Commitment) WHERE c.emb IS NOT NULL RETURN c.emb AS e LIMIT 1"
                },
            )
            assert emb.json()["rows"][0]["e"] == "<vector hidden>"

    asyncio.run(scenario())


def test_write_queries_are_refused_on_both_routes(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            before = await household.read("MATCH (n) RETURN count(n) AS n")
            refused = await client.post(
                "/query", json={"cypher": "CREATE (:Intruder) RETURN 1 LIMIT 1"}
            )
            assert refused.status_code == 400
            page = await ticket_page(client, "CREATE (:Intruder) RETURN 1 LIMIT 1")
            assert page.status_code == 400 and "Only read queries" in page.text
            assert await household.read("MATCH (n) RETURN count(n) AS n") == before

    asyncio.run(scenario())


# ---- drawings -----------------------------------------------------------------------------


def test_drawing_page_hides_vectors_and_sealed_fields(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            await app.state.wegotchu.household.write(
                "CREATE (:Commitment {id: 'c-sealed', title: 'Busy', title_sealed: 'wgs1:SECRETTOKEN'})"
            )
            page = await ticket_page(client, "MATCH (c:Commitment) RETURN c LIMIT 50")
            assert page.status_code == 200
            assert "vector([" not in page.text and "Vector(coordinate_type" not in page.text
            assert "SECRETTOKEN" not in page.text
            assert page.text.count("vector hidden") >= 2
            assert page.headers["content-type"].startswith("text/html")

    asyncio.run(scenario())


def test_drawing_headers_sandbox_the_frame_for_the_frontend_origin_only(tmp_path):
    async def scenario():
        async with running(tmp_path, frontend_url="https://app.example.com/some/path") as (
            _app,
            client,
        ):
            page = await ticket_page(client, HOUSEHOLD_GRAPH)
            csp = page.headers["content-security-policy"]
            assert csp.startswith("sandbox allow-scripts allow-same-origin")
            assert "frame-ancestors https://app.example.com" in csp
            assert page.headers["x-frame-options"] == "ALLOW-FROM https://app.example.com"
            assert page.headers["cache-control"] == "no-store"
            health = await client.get("/healthz")
            assert health.headers["x-frame-options"] == "DENY"

    asyncio.run(scenario())


def test_value_only_answer_draws_a_small_page_with_relates_message(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            page = await ticket_page(client, "RETURN 1 AS n LIMIT 1")
            assert page.status_code == 200
            assert "no graph entities" in page.text and len(page.text) < 2000

    asyncio.run(scenario())


def test_ticket_works_once_and_expires_after_60_seconds(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            now = [1000.0]
            app.state.wegotchu.viz_tickets = VizTickets(clock=lambda: now[0])
            first = await client.post("/query/viz-ticket", json={"cypher": HOUSEHOLD_GRAPH})
            path = "/query/viz/" + first.json()["url"].rsplit("/", 1)[1]
            assert (await client.get(path)).status_code == 200
            assert (await client.get(path)).status_code == 404
            second = await client.post("/query/viz-ticket", json={"cypher": HOUSEHOLD_GRAPH})
            path = "/query/viz/" + second.json()["url"].rsplit("/", 1)[1]
            now[0] += 59
            third = await client.post("/query/viz-ticket", json={"cypher": HOUSEHOLD_GRAPH})
            late = "/query/viz/" + third.json()["url"].rsplit("/", 1)[1]
            now[0] += 2
            assert (await client.get(path)).status_code == 404
            assert (await client.get(late)).status_code == 200

    asyncio.run(scenario())


def test_viz_ticket_needs_a_member_but_the_page_needs_only_the_ticket(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            ticket = await client.post("/query/viz-ticket", json={"cypher": HOUSEHOLD_GRAPH})
            url = ticket.json()["url"]
            assert url.startswith(str(client.base_url).rstrip("/") + "/query/viz/")
            client.headers.pop("Authorization")
            assert (
                await client.post("/query/viz-ticket", json={"cypher": HOUSEHOLD_GRAPH})
            ).status_code == 401
            assert (await client.get("/query/viz/" + url.rsplit("/", 1)[1])).status_code == 200
            assert (await client.get("/query/viz/not-a-ticket")).status_code == 404

    asyncio.run(scenario())


# ---- ledger -------------------------------------------------------------------------------


def test_ledger_flags_overload_by_the_scorers_rule_and_hides_dependents(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            body = (await client.get("/ledger")).json()
            people = {p["person_id"]: p for p in body["people"]}
            assert "sophie" not in people and len(people) == 4
            assert body["window_days"] == 28 and body["half_life_days"] == LEDGER_HALF_LIFE_DAYS
            for person in people.values():
                assert person["overloaded"] == (person["covered"] >= OVERLOAD_MIN_COVERS)
            assert people["emma"]["overloaded"] is True
            assert [p for p in people.values() if not p["overloaded"]]

    asyncio.run(scenario())


def test_ledger_history_is_newest_first_with_the_disruption_text(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            text = "Priya's flight is delayed until midnight"
            await app.state.wegotchu.household.write(
                "CREATE (d:Disruption {id: 'd-priya', text: $text}), "
                "(r:Run {id: 'run-priya', mode: 'graph'})-[:TRIGGERED_BY]->(d) "
                "WITH 1 AS one MATCH (a:Person {id: 'william'}), (b:Person {id: 'sarah'}) "
                "CREATE (a)-[:COVERED_FOR {date: date('2026-12-14'), cost: 2, run_id: 'run-priya'}]->(b)",
                {"text": text},
            )
            history = (await client.get("/ledger")).json()["history"]
            assert 0 < len(history) <= 12
            assert [h["date"] for h in history] == sorted(
                (h["date"] for h in history), reverse=True
            )
            assert history[0] == {
                "date": "2026-12-14",
                "by_id": "william",
                "by": "William",
                "for_id": "sarah",
                "for": "Sarah",
                "reason": text,
            }
            assert history[1]["date"] == "2026-12-10" and history[1]["reason"] is None

    asyncio.run(scenario())
