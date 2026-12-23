"""Conceal busy-only titles at storage time and reveal them only to their owner."""

from .actor import GuardFailed
from .vault import SealError


class NotOwner(PermissionError):
    pass


class UnknownCommitment(KeyError):
    pass


def conceal(keys, owner_id, title) -> tuple[str, str]:
    return "Busy", keys.seal(owner_id, title)


def reveal(keys, owner_id, row, viewer_id) -> str:
    if row.get("visibility") == "busy_only" or row.get("title_sealed"):
        if viewer_id == owner_id and keys is not None and row.get("title_sealed"):
            try:
                return keys.unseal(owner_id, row["title_sealed"])
            except SealError:  # taken over: still sealed under the previous owner's key
                return "Busy"
        return "Busy"
    return row["title"]


async def set_visibility(household, keys, embedder, owner_id, commitment_id, visibility):
    if visibility not in ("shared", "busy_only"):
        raise ValueError("invalid visibility")
    rows = await household.read(
        "MATCH (c:Commitment {id: $id}) RETURN c.owner_id AS owner_id, c.title AS title, "
        "c.title_sealed AS title_sealed, c.visibility AS visibility, c.version AS version",
        {"id": commitment_id},
    )
    if not rows:
        raise UnknownCommitment(commitment_id)
    row = rows[0]
    if row["owner_id"] != owner_id:
        raise NotOwner(commitment_id)
    title = reveal(keys, owner_id, row, owner_id)
    shown, sealed = conceal(keys, owner_id, title) if visibility == "busy_only" else (title, None)
    try:
        return await household.transaction(
            [
                (
                    (
                        "MATCH (c:Commitment {id: $id, owner_id: $owner, version: $version}) "
                        "SET c.title = $title, c.title_sealed = $sealed, c.visibility = $visibility, "
                        "c.version = c.version + 1, c.emb = vector($embedding, 384, FLOAT32) RETURN c.id AS id"
                    ),
                    {
                        "id": commitment_id,
                        "owner": owner_id,
                        "version": row["version"],
                        "title": shown,
                        "sealed": sealed,
                        "visibility": visibility,
                        "embedding": embedder.embed([shown])[0],
                    },
                )
            ],
            guards={0: 1},
        )
    except GuardFailed:
        # A concurrent import/apply won the version guard; never overwrite its data.
        from ..planning.apply import HouseholdChanged

        raise HouseholdChanged("household changed, re-run") from None
