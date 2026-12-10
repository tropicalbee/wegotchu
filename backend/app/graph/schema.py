"""Graph uniqueness constraints."""

HOUSEHOLD_CONSTRAINTS = [
    f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE"
    for label in ("Person", "Commitment", "Location", "Run", "Plan")
]
HOUSEHOLD_CONSTRAINTS.append(
    "CREATE VECTOR INDEX commitment_title IF NOT EXISTS FOR (c:Commitment) ON (c.emb) "
    "WITH [c.owner_id] OPTIONS {indexConfig: {`vector.dimensions`: 384, "
    "`vector.similarity_function`: 'cosine'}}"
)
PRIVATE_CONSTRAINTS = [
    f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE"
    for label in ("Constraint", "Preference", "Limit")
]


async def apply_schema(actor, statements) -> None:
    for statement in statements:
        await actor.write(statement, {})
