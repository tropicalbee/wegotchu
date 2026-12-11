"""Build exactly one person's private graph."""

import asyncio
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..ingest.seed import PrivateSeed
from .actor import StoreActor
from .schema import PRIVATE_CONSTRAINTS, apply_schema
from .vault import PREFIX, KeyRing


def _unseal(keys: KeyRing, person_id: str, value: Any) -> Any:
    if isinstance(value, str):
        return keys.unseal(person_id, value) if value.startswith(PREFIX) else value
    if isinstance(value, list):
        return [_unseal(keys, person_id, item) for item in value]
    if isinstance(value, dict):
        return {key: _unseal(keys, person_id, item) for key, item in value.items()}
    return value


class PrivateStore:
    """The only seam onto one person's private store: seals on write, unseals on read."""

    def __init__(self, actor: StoreActor, person_id: str, keys: KeyRing) -> None:
        self._actor = actor
        self.person_id = person_id
        self._keys = keys

    @property
    def path(self) -> str:
        return self._actor.path

    def seal(self, text: str) -> str:
        return self._keys.seal(self.person_id, text)

    async def read(
        self, cypher: str, params: Mapping[str, Any] | None = None, limit: int | None = None
    ) -> list[dict[str, Any]]:
        rows = await self._actor.read(cypher, params, limit=limit)
        return [_unseal(self._keys, self.person_id, row) for row in rows]

    async def transaction(
        self, statements: Sequence[tuple[str, Mapping[str, Any] | None]]
    ) -> str | None:
        return await self._actor.transaction(statements)

    async def write(self, cypher: str, params: Mapping[str, Any] | None = None) -> str | None:
        return await self._actor.transaction([(cypher, params)])

    async def start(self) -> None:
        await self._actor.start()

    async def flush(self) -> None:
        await self._actor.flush()

    async def close(self) -> None:
        await self._actor.close()


async def build_private(store: PrivateStore, private: PrivateSeed) -> dict[str, int]:
    constraints = [
        {
            "id": f"{private.person_id}:{item.commitment_uid}",
            "commitment_uid": item.commitment_uid,
            "flexibility": item.flexibility,
            "alternatives_json": store.seal(
                json.dumps([v.model_dump(mode="json") for v in item.alternatives])
            ),
            "private_text": store.seal(item.private_text),
        }
        for item in private.constraints
    ]
    preferences = [{**p.model_dump(), "text": store.seal(p.text)} for p in private.preferences]
    limits = [{**p.model_dump(), "text": store.seal(p.text)} for p in private.limits]
    await apply_schema(store, PRIVATE_CONSTRAINTS)
    await store.transaction(
        [
            ("UNWIND $rows AS row CREATE (n:Constraint) SET n = row", {"rows": constraints}),
            ("UNWIND $rows AS row CREATE (n:Preference) SET n = row", {"rows": preferences}),
            ("UNWIND $rows AS row CREATE (n:Limit) SET n = row", {"rows": limits}),
        ]
    )
    result = {}
    for label in ("Constraint", "Preference", "Limit"):
        result[label] = (await store.read(f"MATCH (n:{label}) RETURN count(n) AS n"))[0]["n"]
    return result


class PrivateRegistry:
    """Own the lifetime of each thread-bound private graph, including runtime members."""

    def __init__(self, data_dir, keys: KeyRing, stores: dict[str, PrivateStore]):
        self.data_dir = Path(data_dir)
        self.keys = keys
        self.stores = stores
        self._lock = asyncio.Lock()

    async def open(self, person_id: str, *, build: PrivateSeed | None = None) -> PrivateStore:
        async with self._lock:
            store = self.stores.get(person_id)
            if store is None:
                path = self.data_dir / "private" / person_id
                if path.exists() and not self.keys.has_key(person_id):
                    raise RuntimeError(
                        f"private store for {person_id} exists but its key is missing; "
                        "run: python tasks.py reset"
                    )
                self.keys.seal(person_id, "")
                actor = StoreActor(path)
                try:
                    await actor.start()
                    store = PrivateStore(actor, person_id, self.keys)
                    await apply_schema(store, PRIVATE_CONSTRAINTS)
                except BaseException:
                    await actor.close()
                    raise
                self.stores[person_id] = store
            if build is not None:
                await store.write("MATCH (n) DETACH DELETE n")
                await build_private(store, build)
            return store

    def get(self, person_id: str) -> PrivateStore | None:
        return self.stores.get(person_id)

    async def flush_all(self) -> None:
        async with self._lock:
            for store in self.stores.values():
                await store.flush()

    async def close_all(self) -> None:
        async with self._lock:
            stores = list(self.stores.values())
            self.stores.clear()
            for store in stores:
                try:
                    await store.flush()
                finally:
                    await store.close()

    async def reset(self) -> None:
        await self.close_all()
