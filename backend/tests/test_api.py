import asyncio
import json
from contextlib import asynccontextmanager

import httpx
from backend.app.config import Settings
from backend.app.graph.actor import StoreActor
from backend.app.main import create_app


def make_settings(tmp_path, **kw):
    return Settings(
        data_dir=tmp_path / "data", llm_provider="mock", embeddings="mock", _env_file=None, **kw
    )


@asynccontextmanager
async def running(tmp_path, **kw):
    app = create_app(make_settings(tmp_path, **kw))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            code = await app.state.wegotchu.auth.create_invite("sarah")
            _, token = await app.state.wegotchu.auth.join(code)
            client.headers["Authorization"] = f"Bearer {token}"
            yield app, client


async def use_member(app, client, person_id):
    code = await app.state.wegotchu.auth.create_invite(person_id)
    _, token = await app.state.wegotchu.auth.join(code)
    client.headers["Authorization"] = f"Bearer {token}"


def parse_sse(text):
    events = []
    for block in text.replace("\r\n", "\n").strip().split("\n\n"):
        name, data = None, None
        for line in block.split("\n"):
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data = line[5:].strip()
        if name:
            events.append((name, json.loads(data)))
    return events


def test_household_graph_has_people_and_pickup(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            response = await client.get("/household/graph")
            assert response.status_code == 200
            body = response.json()
            people = [n for n in body["nodes"] if n["data"]["type"] == "Person"]
            assert len(people) == 5
            pickup = next(
                n["data"] for n in body["nodes"] if n["data"]["label"] == "Sophie school pickup"
            )
            assert "emb" not in pickup
            sophie = next(n["data"]["id"] for n in people if n["data"]["label"] == "Sophie")
            assert any(
                e["data"]["type"] == "FOR"
                and e["data"]["source"] == pickup["id"]
                and e["data"]["target"] == sophie
                for e in body["edges"]
            )

    asyncio.run(scenario())


def test_query_endpoint(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            ok = await client.post(
                "/query", json={"cypher": "MATCH (p:Person) RETURN p.name AS name LIMIT 10"}
            )
            assert ok.status_code == 200
            assert {r["name"] for r in ok.json()["rows"]} >= {"Sarah", "William"}
            assert ok.json()["truncated"] is False
            household = app.state.wegotchu.household
            before = await household.read("MATCH (n) RETURN count(n) AS n")
            write = await client.post("/query", json={"cypher": "CREATE (:X)"})
            assert write.status_code == 400
            assert "only read-only queries are allowed" in write.json()["detail"]
            assert await household.read("MATCH (n) RETURN count(n) AS n") == before
            bad = await client.post("/query", json={"cypher": "MATC (n) RETURN n"})
            assert bad.status_code == 400 and "syntax error" in bad.json()["detail"]
            many = await client.post(
                "/query", json={"cypher": "UNWIND range(1, 60) AS i RETURN i AS i LIMIT 50"}
            )
            body = many.json()
            assert len(body["rows"]) == 50 and body["truncated"] is False
            assert body["columns"] == ["i"]
            empty = await client.post("/query", json={"cypher": ""})
            assert empty.status_code == 422

    asyncio.run(scenario())


def test_ledger_shows_emma_overloaded(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            body = (await client.get("/ledger")).json()
            people = {p["person_id"]: p for p in body["people"]}
            assert people["emma"]["covered"] == 3
            assert people["emma"]["load"] == max(p["load"] for p in people.values())

    asyncio.run(scenario())


def test_concurrent_requests_do_not_break_actors(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            calls = []
            for i in range(5):
                calls.append(client.get("/household/graph"))
                # One explorer query (background lane; one slot per member) and four
                # ordinary household reads (normal lane).
                if i == 0:
                    calls.append(
                        client.post(
                            "/query",
                            json={"cypher": "MATCH (p:Person) RETURN p.id AS id LIMIT 10"},
                        )
                    )
                else:
                    calls.append(client.get("/ledger"))
            responses = await asyncio.gather(*calls)
            assert [r.status_code for r in responses] == [200] * 10

    asyncio.run(scenario())


def test_lifespan_flushes_both_stores_and_store_reopens(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            await app.state.wegotchu.household.write("CREATE (:Marker {id: 'm1'})")
        data = tmp_path / "data"
        assert (data / "household" / "graph.json").exists()
        assert (data / "private" / "ellie" / "graph.json").exists()
        marker = json.dumps(json.loads((data / "household" / "graph.json").read_text("utf-8")))
        assert "Marker" in marker
        reopened = StoreActor(data / "household")
        try:
            rows = await reopened.read("MATCH (p:Person) RETURN count(p) AS n")
            assert rows == [{"n": 5}]
        finally:
            await reopened.close()

    asyncio.run(scenario())


def test_reset_is_forbidden_by_default_and_rebuilds_when_allowed(tmp_path):
    async def scenario():
        async with running(tmp_path / "a") as (_app, client):
            assert (await client.post("/household/reset")).status_code == 403
        async with running(tmp_path / "b", allow_reset=True) as (app, client):
            household = app.state.wegotchu.household
            await household.write("CREATE (:Person {id: 'extra', name: 'Extra'})")
            assert (await client.post("/household/reset")).status_code == 200
            rows = await household.read("MATCH (p:Person) RETURN count(p) AS n")
            assert rows == [{"n": 5}]
            assert (await client.post("/household/reset?empty=1")).status_code == 200
            assert await household.read("MATCH (p:Person) RETURN count(p) AS n") == [{"n": 0}]

    asyncio.run(scenario())


def test_stubs_and_missing_key(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            assert (await client.post("/household/import-ics")).status_code == 422
            assert (await client.get("/builder/pending")).status_code == 200
            assert (await client.get("/runs/nope")).status_code == 404
            assert (await client.get("/runs/nope/stream")).status_code == 404
            assert (await client.get("/export/nobody.ics")).status_code == 403
            assert (await client.post("/plans/nope/apply")).status_code == 404
        async with running(tmp_path / "live") as (app, client):
            app.state.wegotchu.settings = app.state.wegotchu.settings.model_copy(
                update={"llm_provider": "groq", "groq_api_key": ""}
            )
            response = await client.post("/runs", json={"text": "Sarah's weekly sync is late"})
            assert response.status_code == 400 and "GROQ_API_KEY" in response.json()["detail"]

    asyncio.run(scenario())


def test_run_without_words_is_rejected_before_it_starts(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            for text in ("\U0001f355\U0001f355", "https://evil.example.com/x"):
                response = await client.post("/runs", json={"text": text})
                assert response.status_code == 422, response.text
            assert app.state.wegotchu.runs == {}

    asyncio.run(scenario())
