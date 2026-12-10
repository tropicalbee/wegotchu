"""Bearer tokens and single-use household invites.

All persistence goes through StoreActor instances; raw credentials never enter Relate.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..graph.actor import GuardFailed, StoreActor


def utc_now() -> datetime:
    return datetime.now(UTC)


class AuthError(Exception):
    pass


class Unauthenticated(AuthError):
    pass


class InvalidInvite(AuthError):
    pass


class Forbidden(AuthError):
    pass


@dataclass(frozen=True)
class Member:
    person_id: str
    admin: bool


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class AuthStore:
    def __init__(
        self,
        auth: StoreActor,
        household: StoreActor,
        *,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.auth = auth
        self.household = household
        self.now = now

    async def create_invite(self, person_id: str, *, ttl: timedelta = timedelta(hours=24)) -> str:
        people = await self.household.read(
            "MATCH (p:Person {id: $person_id}) RETURN p.has_agent AS has_agent",
            {"person_id": person_id},
        )
        if not people or not people[0].get("has_agent", False):
            raise ValueError("person cannot hold a token")
        if ttl <= timedelta(0):
            raise ValueError("ttl must be positive")
        code = "wgi_" + secrets.token_urlsafe(24)
        await self.auth.write(
            "CREATE (i:Invite {id: $id, person_id: $person_id, code_hash: $code_hash, expires_at: $expires_at, used_at: NULL})",
            {
                "id": secrets.token_hex(16),
                "person_id": person_id,
                "code_hash": _digest(code),
                "expires_at": self.now() + ttl,
            },
        )
        return code

    async def join(self, code: str) -> tuple[Member, str]:
        if not isinstance(code, str) or not code.startswith("wgi_"):
            raise InvalidInvite("invalid invite")
        code_hash = _digest(code)
        now = self.now()
        token = "wgt_" + secrets.token_urlsafe(32)
        token_id = secrets.token_hex(16)
        try:
            await self.auth.transaction(
                [
                    (
                        (
                            "MATCH (i:Invite {code_hash: $code_hash}) "
                            "WHERE i.used_at IS NULL AND i.expires_at > $now "
                            "SET i.used_at = $now "
                            "CREATE (t:Token {id: $id, person_id: i.person_id, token_hash: $token_hash, created_at: $now, revoked_at: NULL}) "
                            "RETURN t.person_id AS person_id"
                        ),
                        {
                            "code_hash": code_hash,
                            "now": now,
                            "id": token_id,
                            "token_hash": _digest(token),
                        },
                    ),
                ],
                guards={0: 1},
            )
        except GuardFailed as exc:
            raise InvalidInvite("invalid invite") from exc
        rows = await self.auth.read(
            "MATCH (t:Token {id: $id}) RETURN t.person_id AS person_id",
            {"id": token_id},
        )
        if not rows:
            raise InvalidInvite("invalid invite")
        people = await self.household.read(
            "MATCH (p:Person {id: $person_id}) RETURN p.admin AS admin, p.has_agent AS has_agent",
            {"person_id": rows[0]["person_id"]},
        )
        if not people or not people[0].get("has_agent", False):
            raise InvalidInvite("invalid invite")
        return Member(rows[0]["person_id"], bool(people[0].get("admin", False))), token

    async def authenticate(self, token: str) -> Member:
        if not isinstance(token, str) or not token.startswith("wgt_"):
            raise Unauthenticated("unauthenticated")
        rows = await self.auth.read(
            "MATCH (t:Token {token_hash: $token_hash}) WHERE t.revoked_at IS NULL RETURN t.person_id AS person_id",
            {"token_hash": _digest(token)},
        )
        if not rows:
            raise Unauthenticated("unauthenticated")
        people = await self.household.read(
            "MATCH (p:Person {id: $person_id}) RETURN p.admin AS admin, p.has_agent AS has_agent",
            {"person_id": rows[0]["person_id"]},
        )
        if not people or not people[0].get("has_agent", False):
            raise Unauthenticated("unauthenticated")
        return Member(rows[0]["person_id"], bool(people[0].get("admin", False)))

    async def revoke(self, token: str) -> None:
        await self.authenticate(token)
        await self.auth.write(
            "MATCH (t:Token {token_hash: $token_hash}) SET t.revoked_at = $now",
            {"token_hash": _digest(token), "now": self.now()},
        )
