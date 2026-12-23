"""Upgrade an existing household store, one numbered migration at a time."""

# Number -> the statements that bring a store up to it. A store without a version is 1.
# A household reset forgets the version, so every migration must be safe to run twice.
MIGRATIONS: dict[int, list[tuple[str, dict]]] = {}

NEWER = "This family's data comes from a newer wegotchu. Update the app, then start it again."
STAMP = "MERGE (m:Meta {id: 'schema'}) SET m.version = $version"


class NewerData(RuntimeError):
    pass


async def migrate(household, *, fresh: bool) -> None:
    """Run what is missing, each in one transaction. Call before anything else writes."""
    latest = max(MIGRATIONS, default=1)
    rows = await household.read("MATCH (m:Meta {id: 'schema'}) RETURN m.version AS version")
    version = rows[0]["version"] if rows else (latest if fresh else 1)
    if version > latest:
        raise NewerData(NEWER)
    for number in sorted(MIGRATIONS):
        if number > version:
            await household.transaction([*MIGRATIONS[number], (STAMP, {"version": number})])
            version = number
    if not rows:
        await household.write(STAMP, {"version": version})
