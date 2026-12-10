"""Build exactly one person's private graph."""

import json

from ..ingest.seed import PrivateSeed
from .schema import PRIVATE_CONSTRAINTS, apply_schema


async def build_private(actor, private: PrivateSeed) -> dict[str, int]:
    constraints = [
        {
            "id": f"{private.person_id}:{item.commitment_uid}",
            "commitment_uid": item.commitment_uid,
            "flexibility": item.flexibility,
            "alternatives_json": json.dumps([v.model_dump(mode="json") for v in item.alternatives]),
            "private_text": item.private_text,
        }
        for item in private.constraints
    ]
    preferences = [p.model_dump() for p in private.preferences]
    limits = [p.model_dump() for p in private.limits]
    await apply_schema(actor, PRIVATE_CONSTRAINTS)
    await actor.transaction(
        [
            ("UNWIND $rows AS row CREATE (n:Constraint) SET n = row", {"rows": constraints}),
            ("UNWIND $rows AS row CREATE (n:Preference) SET n = row", {"rows": preferences}),
            ("UNWIND $rows AS row CREATE (n:Limit) SET n = row", {"rows": limits}),
        ]
    )
    result = {}
    for label in ("Constraint", "Preference", "Limit"):
        result[label] = (await actor.read(f"MATCH (n:{label}) RETURN count(n) AS n"))[0]["n"]
    return result
