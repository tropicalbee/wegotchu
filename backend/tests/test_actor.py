"""Integration tests for the actor against real Relate stores."""

import asyncio
import json

import anyio
import httpx
import pytest
import relate
from backend.app.graph.actor import (
    GuardFailed,
    ReadOnlyViolation,
    StoreActor,
    StoreClosed,
    run_with_retries,
)
from fastapi import FastAPI


def test_concurrent_reads_and_writes(tmp_path):
    async def exercise():
        actor = StoreActor(tmp_path / "store")
        try:

            async def write_and_read(index):
                await actor.write("CREATE (:Item {id: $id})", {"id": index})
                return await actor.read("MATCH (n:Item) RETURN count(n) AS count")

            results = await asyncio.gather(*(write_and_read(i) for i in range(50)))
            assert len(results) == 50
            assert await actor.read("MATCH (n:Item) RETURN count(n) AS count") == [{"count": 50}]
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_fastapi_async_and_sync_handlers(tmp_path):
    async def exercise():
        actor = StoreActor(tmp_path / "store")
        await actor.start()
        app = FastAPI()

        @app.post("/async/{number}")
        async def async_route(number: int):
            await actor.write("CREATE (:Item {id: $id})", {"id": number})
            return {"ok": True}

        @app.post("/sync/{number}")
        def sync_route(number: int):
            async def write():
                await actor.write("CREATE (:Item {id: $id})", {"id": number})

            anyio.from_thread.run(write)
            return {"ok": True}

        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                responses = await asyncio.gather(
                    *(client.post(f"/{'async' if i % 2 else 'sync'}/{i}") for i in range(50))
                )
            assert all(response.status_code == 200 for response in responses)
            assert await actor.read("MATCH (n:Item) RETURN count(n) AS count") == [{"count": 50}]
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_read_guard_and_limit(tmp_path):
    async def exercise():
        actor = StoreActor(tmp_path / "store")
        try:
            await actor.write("CREATE (:Item {id: 1})")
            for statement in (
                "CREATE (:Item)",
                "MERGE (:Item {id: 2})",
                "MATCH (n:Item) SET n.id = 2",
                "MATCH (n:Item) DELETE n",
                "CREATE CONSTRAINT FOR (n:Item) REQUIRE n.id IS UNIQUE",
            ):
                with pytest.raises(ReadOnlyViolation):
                    await actor.read(statement)
            assert await actor.read("MATCH (n:Item) RETURN n.id AS id") == [{"id": 1}]
            await actor.write("UNWIND range(2, 60) AS i CREATE (:Item {id: i})")
            assert len(await actor.read("MATCH (n:Item) RETURN n.id AS id")) == 60
            assert len(await actor.read("MATCH (n:Item) RETURN n.id AS id", limit=3)) == 3
            assert await actor.read("MATCH (n:Item) RETURN n.id AS id", limit=0) == []
            with pytest.raises(ValueError):
                await actor.read("RETURN 1", limit=-1)
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_transaction_rollback(tmp_path):
    async def exercise():
        actor = StoreActor(tmp_path / "store")
        try:
            await actor.write("CREATE CONSTRAINT FOR (n:Item) REQUIRE n.id IS UNIQUE")
            with pytest.raises(relate.IntegrityError):
                await actor.transaction(
                    [("CREATE (:Item {id: 1})", None), ("CREATE (:Item {id: 1})", None)]
                )
            assert await actor.read("MATCH (n:Item) RETURN count(n) AS count") == [{"count": 0}]
            assert (await actor.write("CREATE (:Item {id: 2})")).startswith("relate:")
        finally:
            await actor.close()

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "retryable, max_retries, expected", [(True, 3, 4), (False, 3, 1), (None, 3, 1)]
)
def test_retry_policy(retryable, max_retries, expected):
    count = 0
    error = relate.OperationalError("failure")
    if retryable is not None:
        error.retryable = retryable

    def attempt():
        nonlocal count
        count += 1
        raise error

    with pytest.raises(relate.OperationalError) as caught:
        run_with_retries(attempt, max_retries)
    assert caught.value is error
    assert count == expected


def test_retry_then_success():
    count = 0

    def attempt():
        nonlocal count
        count += 1
        if count < 3:
            error = relate.OperationalError("transient")
            error.retryable = True
            raise error
        return "done"

    assert run_with_retries(attempt, 3) == "done"
    assert count == 3


def test_flush_writes_json_snapshot(tmp_path):
    async def exercise():
        path = tmp_path / "store"
        actor = StoreActor(path)
        try:
            await actor.write("CREATE (:Item {id: 'written'})")
            await actor.flush()
            assert "written" in (path / "graph.json").read_text(encoding="utf-8")
            assert "json" in json.dumps(json.loads((path / "manifest.json").read_text()))
        finally:
            await actor.close()

    asyncio.run(exercise())


def test_close_and_reopen(tmp_path):
    async def exercise():
        path = tmp_path / "store"
        actor = StoreActor(path)
        await actor.write("CREATE (:Item {id: 1})")
        await asyncio.gather(actor.close(), actor.close())
        await actor.close()
        for call in (
            actor.start(),
            actor.read("RETURN 1"),
            actor.write("CREATE (:Item)"),
            actor.transaction([]),
            actor.flush(),
        ):
            with pytest.raises(StoreClosed):
                await call
        reopened = StoreActor(path)
        try:
            assert await reopened.read("MATCH (n:Item) RETURN count(n) AS count") == [{"count": 1}]
        finally:
            await reopened.close()

    asyncio.run(exercise())


def test_read_only_snapshot(tmp_path):
    async def exercise():
        path = tmp_path / "store"
        writer = StoreActor(path)
        reader = StoreActor(path, read_only=True)
        try:
            await writer.write("CREATE (:Item {id: 1})")
            await writer.flush()
            await reader.start()
            await writer.write("CREATE (:Item {id: 2})")
            await writer.flush()
            assert await reader.read("MATCH (n:Item) RETURN count(n) AS count") == [{"count": 1}]
            with pytest.raises(ReadOnlyViolation):
                await reader.write("CREATE (:Item)")
            with pytest.raises(ReadOnlyViolation):
                await reader.transaction([("CREATE (:Item)", None)])
            assert await writer.read("MATCH (n:Item) RETURN count(n) AS count") == [{"count": 2}]
        finally:
            await reader.close()
            await writer.close()

    asyncio.run(exercise())


def test_transaction_guard_rolls_back_on_too_few_rows(tmp_path):
    async def exercise():
        actor = StoreActor(tmp_path / "store")
        try:
            statements = [
                ("CREATE (:Item {id: 1})", None),
                ("MATCH (n:Item {id: 99}) RETURN n.id", None),
                ("CREATE (:Item {id: 2})", None),
            ]
            with pytest.raises(GuardFailed):
                await actor.transaction(statements, guards={1: 1})
            assert await actor.read("MATCH (n:Item) RETURN count(n) AS count") == [{"count": 0}]
            # A satisfied guard commits everything, and the actor stays usable.
            await actor.transaction(
                [("CREATE (:Item {id: 3})", None), ("MATCH (n:Item {id: 3}) RETURN n.id", None)],
                guards={1: 1},
            )
            assert await actor.read("MATCH (n:Item) RETURN count(n) AS count") == [{"count": 1}]
        finally:
            await actor.close()

    asyncio.run(exercise())
