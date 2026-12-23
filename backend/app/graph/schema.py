"""Graph uniqueness constraints."""

HOUSEHOLD_CONSTRAINTS = [
    f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE"
    for label in ("Person", "Commitment", "Location", "Run", "Plan", "Household", "ChatMessage")
]
HOUSEHOLD_CONSTRAINTS.append(
    "CREATE INDEX chat_message_ts IF NOT EXISTS FOR (m:ChatMessage) ON (m.ts)"
)
HOUSEHOLD_CONSTRAINTS.append(
    "CREATE VECTOR INDEX commitment_title IF NOT EXISTS FOR (c:Commitment) ON (c.emb) "
    "WITH [c.owner_id] OPTIONS {indexConfig: {`vector.dimensions`: 384, "
    "`vector.similarity_function`: 'cosine'}}"
)
PRIVATE_CONSTRAINTS = [
    f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE"
    for label in ("Constraint", "Preference", "Limit")
]

AUTH_CONSTRAINTS = [
    f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE"
    for label in ("Invite", "Token", "Feed", "SetupCode", "PushAddress")
]
AUTH_CONSTRAINTS += [
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Invite) REQUIRE n.code_hash IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Token) REQUIRE n.token_hash IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Feed) REQUIRE n.token_hash IS UNIQUE",
]


async def initialize_auth(actor) -> None:
    await apply_schema(actor, AUTH_CONSTRAINTS)


async def apply_schema(actor, statements) -> None:
    for statement in statements:
        await actor.write(statement, {})
