"""Readiness: does every open store still answer. The only place that decides it."""

import asyncio

from .api.deps import AppState

READY_TIMEOUT_S = 3.0


async def _answers(store) -> bool:
    try:
        await asyncio.wait_for(store.read("RETURN 1 AS n"), READY_TIMEOUT_S)
    except Exception:  # noqa: BLE001 - any failure or timeout means the store is not ready
        return False
    return True


async def failing_stores(state: AppState | None) -> list[str]:
    """Labels of the stores that did not answer, in a fixed order. Never raises or names a person."""
    if state is None:
        return ["starting"]
    private = list(state.registry.stores.values())
    household, auth, *others = await asyncio.gather(
        _answers(state.household), _answers(state.auth_actor), *(_answers(s) for s in private)
    )
    failed = []
    if not household:
        failed.append("household")
    if not auth:
        failed.append("auth")
    if not all(others):
        failed.append("private")
    return failed
