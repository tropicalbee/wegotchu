"""Bearer tokens and single-use household invites.

All persistence goes through StoreActor instances; raw credentials never enter Relate.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..config import (
    DEVICE_LINK_TTL_MINUTES,
    GUEST_TTL_HOURS,
    INVITE_TTL_HOURS,
    TOKEN_ABSOLUTE_DAYS,
    TOKEN_LAST_USED_WRITE_HOURS,
    TOKEN_LIFETIME_DAYS,
    TOKEN_REFRESH_AFTER_HOURS,
)
from ..graph.actor import GuardFailed, StoreActor


def utc_now() -> datetime:
    return datetime.now(UTC)


def _token_expiry(created: datetime, expires: datetime | None) -> datetime:
    """When a token stops working: its sliding expiry, never past the absolute limit."""
    sliding = expires or created + timedelta(days=TOKEN_LIFETIME_DAYS)
    return min(sliding, created + timedelta(days=TOKEN_ABSOLUTE_DAYS))


class AuthError(Exception):
    pass


class Unauthenticated(AuthError):
    pass


DEAD_LINK = "This link doesn’t work any more. Ask for a new one."
END_INVITES = "MATCH (i:Invite {person_id: $person}) WHERE i.used_at IS NULL SET i.used_at = $now"


class InvalidInvite(AuthError):
    pass


class Forbidden(AuthError):
    pass


class InvalidRecovery(AuthError):
    pass


class UnknownDevice(AuthError):
    pass


@dataclass(frozen=True)
class Member:
    person_id: str
    admin: bool
    guest: bool = False


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _as_datetime(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value


def _new_recovery_code() -> str:
    return "wgr_" + secrets.token_urlsafe(32)


def _new_token_statement(person_id: str, token: str, now: datetime) -> tuple[str, dict]:
    return (
        (
            "CREATE (:Token {id: $id, person_id: $person, token_hash: $hash, created_at: $now, "
            "revoked_at: NULL, expires_at: $expires, refreshed_at: $now, last_used_at: $now})"
        ),
        {
            "id": secrets.token_hex(16),
            "person": person_id,
            "hash": _digest(token),
            "now": now,
            "expires": now + timedelta(days=TOKEN_LIFETIME_DAYS),
        },
    )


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

    async def create_invite(
        self, person_id: str, *, ttl: timedelta = timedelta(hours=INVITE_TTL_HOURS)
    ) -> str:
        code, _ = await self.issue_invite(person_id, ttl=ttl)
        return code

    async def has_live_token(self, person_id: str) -> bool:
        rows = await self.auth.read(
            "MATCH (t:Token {person_id: $person}) WHERE t.revoked_at IS NULL "
            "RETURN t.created_at AS created_at, t.expires_at AS expires_at",
            {"person": person_id},
        )
        now = self.now()
        return any(
            _token_expiry(_as_datetime(r["created_at"]), _as_datetime(r["expires_at"])) > now
            for r in rows
        )

    async def live_token_ids(self, person_id: str) -> set[str]:
        rows = await self.auth.read(
            "MATCH (t:Token {person_id: $person}) WHERE t.revoked_at IS NULL "
            "RETURN t.id AS id, t.created_at AS created_at, t.expires_at AS expires_at",
            {"person": person_id},
        )
        now = self.now()
        return {
            r["id"]
            for r in rows
            if _token_expiry(_as_datetime(r["created_at"]), _as_datetime(r["expires_at"])) > now
        }

    async def token_id(self, token: str) -> str:
        rows = await self.auth.read(
            "MATCH (t:Token {token_hash: $hash}) RETURN t.id AS id", {"hash": _digest(token)}
        )
        return rows[0]["id"]

    async def end_person(self, person_id: str) -> None:
        """End every way in and every outside link of a removed person; safe to repeat."""
        await self.revoke_tokens(person_id)
        await self.remove_calendar_link(person_id)
        await self.remove_google_link(person_id)
        await self.auth.transaction(
            [
                ("MATCH (r:RecoveryCode {person_id: $person}) DELETE r", {"person": person_id}),
                (
                    "MATCH (a:PushAddress {person_id: $person}) SET a.sealed = NULL",
                    {"person": person_id},
                ),
            ]
        )

    async def create_device_link(self, person_id: str) -> tuple[str, datetime]:
        """A short-lived ordinary invite for the same person; joining adds a device."""
        return await self.issue_invite(person_id, ttl=timedelta(minutes=DEVICE_LINK_TTL_MINUTES))

    async def issue_invite(
        self, person_id: str, *, ttl: timedelta = timedelta(hours=INVITE_TTL_HOURS)
    ) -> tuple[str, datetime]:
        """A single-use invite and the exact expiry stored with it."""
        people = await self.household.read(
            "MATCH (p:Person {id: $person_id}) RETURN p.has_agent AS has_agent",
            {"person_id": person_id},
        )
        if not people or not people[0].get("has_agent", False):
            raise ValueError("person cannot hold a token")
        if ttl <= timedelta(0):
            raise ValueError("ttl must be positive")
        code = "wgi_" + secrets.token_urlsafe(24)
        expires_at = self.now() + ttl
        await self.auth.transaction(
            [
                (END_INVITES, {"person": person_id, "now": self.now()}),
                (
                    "CREATE (i:Invite {id: $id, person_id: $person_id, code_hash: $code_hash, expires_at: $expires_at, used_at: NULL})",
                    {
                        "id": secrets.token_hex(16),
                        "person_id": person_id,
                        "code_hash": _digest(code),
                        "expires_at": expires_at,
                    },
                ),
            ]
        )
        return code, expires_at

    async def join(self, code: str) -> tuple[Member, str]:
        if not isinstance(code, str) or not code.startswith("wgi_"):
            raise InvalidInvite(DEAD_LINK)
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
                            "CREATE (t:Token {id: $id, person_id: i.person_id, token_hash: $token_hash, created_at: $now, revoked_at: NULL, expires_at: $expires, refreshed_at: $now, last_used_at: $now}) "
                            "RETURN t.person_id AS person_id"
                        ),
                        {
                            "code_hash": code_hash,
                            "now": now,
                            "id": token_id,
                            "token_hash": _digest(token),
                            "expires": now + timedelta(days=TOKEN_LIFETIME_DAYS),
                        },
                    ),
                ],
                guards={0: 1},
            )
        except GuardFailed as exc:
            raise InvalidInvite(DEAD_LINK) from exc
        rows = await self.auth.read(
            "MATCH (t:Token {id: $id}) RETURN t.person_id AS person_id",
            {"id": token_id},
        )
        if not rows:
            raise InvalidInvite(DEAD_LINK)
        people = await self.household.read(
            "MATCH (p:Person {id: $person_id}) RETURN p.admin AS admin, p.has_agent AS has_agent, p.guest AS guest",
            {"person_id": rows[0]["person_id"]},
        )
        if not people or not people[0].get("has_agent", False):
            raise InvalidInvite(DEAD_LINK)
        return Member(
            rows[0]["person_id"], bool(people[0].get("admin", False)), bool(people[0]["guest"])
        ), token

    async def authenticate(self, token: str) -> Member:
        if not isinstance(token, str) or not token.startswith("wgt_"):
            raise Unauthenticated("unauthenticated")
        # No lock: reads and the idempotent stamp write go through the store actors, which
        # serialize themselves, so one slow household read must not queue every other member.
        rows = await self.auth.read(
            "MATCH (t:Token {token_hash: $token_hash}) WHERE t.revoked_at IS NULL "
            "RETURN t.person_id AS person_id, t.created_at AS created_at, "
            "t.expires_at AS expires_at, t.refreshed_at AS refreshed_at, "
            "t.last_used_at AS last_used_at",
            {"token_hash": _digest(token)},
        )
        if not rows:
            raise Unauthenticated("unauthenticated")
        row = rows[0]
        created = row["created_at"]
        if isinstance(created, str):
            created = datetime.fromisoformat(created)
        expires = _token_expiry(created, _as_datetime(row["expires_at"]))
        refreshed = row["refreshed_at"] or created
        if isinstance(refreshed, str):
            refreshed = datetime.fromisoformat(refreshed)
        now = self.now()
        if expires <= now:
            raise Unauthenticated("unauthenticated")
        people = await self.household.read(
            "MATCH (p:Person {id: $person_id}) RETURN p.admin AS admin, p.has_agent AS has_agent, p.guest AS guest, p.guest_since AS guest_since",
            {"person_id": row["person_id"]},
        )
        if not people or not people[0].get("has_agent", False):
            raise Unauthenticated("unauthenticated")
        person = people[0]
        if (
            person["guest"]
            and person["guest_since"]
            and now - _as_datetime(person["guest_since"]) > timedelta(hours=GUEST_TTL_HOURS)
        ):
            raise Unauthenticated("unauthenticated")
        last_used = _as_datetime(row["last_used_at"]) or refreshed
        refresh_due = now - refreshed > timedelta(hours=TOKEN_REFRESH_AFTER_HOURS)
        stamp_due = now - last_used > timedelta(hours=TOKEN_LAST_USED_WRITE_HOURS)
        if refresh_due or stamp_due:
            # One write serves both: the device list needs a fresh last-used time at
            # most hourly, and the expiry slides forward at most daily.
            await self.auth.write(
                "MATCH (t:Token {token_hash: $hash}) WHERE t.revoked_at IS NULL "
                "SET t.last_used_at = $now"
                + (", t.expires_at = $expires, t.refreshed_at = $now" if refresh_due else ""),
                {
                    "hash": _digest(token),
                    "expires": min(
                        now + timedelta(days=TOKEN_LIFETIME_DAYS),
                        created + timedelta(days=TOKEN_ABSOLUTE_DAYS),
                    ),
                    "now": now,
                },
            )
        return Member(row["person_id"], bool(person.get("admin", False)), bool(person["guest"]))

    async def revoke(self, token: str) -> None:
        await self.authenticate(token)
        await self.auth.write(
            "MATCH (t:Token {token_hash: $token_hash}) SET t.revoked_at = $now",
            {"token_hash": _digest(token), "now": self.now()},
        )

    async def list_devices(self, person_id: str, current_token: str) -> list[dict]:
        """The member's live sign-ins, newest first. Never a token or its hash."""
        now = self.now()
        rows = await self.auth.read(
            "MATCH (t:Token {person_id: $person}) WHERE t.revoked_at IS NULL "
            "RETURN t.id AS id, t.created_at AS created_at, t.last_used_at AS last_used_at, "
            "t.refreshed_at AS refreshed_at, t.expires_at AS expires_at, "
            "(t.token_hash = $hash) AS current",
            {"person": person_id, "hash": _digest(current_token)},
        )
        devices = []
        for row in rows:
            created = _as_datetime(row["created_at"])
            expires = _token_expiry(created, _as_datetime(row["expires_at"]))
            if expires <= now:
                continue
            last_used = _as_datetime(row["last_used_at"]) or _as_datetime(row["refreshed_at"])
            devices.append(
                {
                    "id": row["id"],
                    "created_at": created.isoformat(),
                    "last_used_at": (last_used or created).isoformat(),
                    "current": bool(row["current"]),
                }
            )
        return sorted(devices, key=lambda d: (d["created_at"], d["id"]), reverse=True)

    async def revoke_device(self, person_id: str, device_id: str) -> None:
        """Revoke one of the member's own sign-ins; any other id looks unknown."""
        try:
            await self.auth.transaction(
                [
                    (
                        (
                            "MATCH (t:Token {id: $id, person_id: $person}) "
                            "WHERE t.revoked_at IS NULL "
                            "SET t.revoked_at = $now RETURN t.id AS id"
                        ),
                        {"id": device_id, "person": person_id, "now": self.now()},
                    )
                ],
                guards={0: 1},
            )
        except GuardFailed:
            raise UnknownDevice("unknown device") from None

    async def _require_live_admin(self, person_id: str) -> dict:
        people = await self.household.read(
            "MATCH (p:Person {id: $id}) RETURN p.admin AS admin, p.has_agent AS has_agent, p.guest AS guest",
            {"id": person_id},
        )
        if not people or not people[0].get("has_agent", False) or not people[0].get("admin", False):
            raise Forbidden("admin required")
        return people[0]

    async def issue_recovery_code(self, person_id: str) -> str:
        """Replace the admin's one recovery code; the new code is shown once, stored hashed."""
        await self._require_live_admin(person_id)
        code = _new_recovery_code()
        await self.auth.write(
            "MERGE (r:RecoveryCode {person_id: $person}) "
            "SET r.code_hash = $hash, r.created_at = $now",
            {"person": person_id, "hash": _digest(code), "now": self.now()},
        )
        return code

    async def recover(self, code: str) -> tuple[Member, str, str]:
        """Trade a recovery code for a token and the next recovery code, once."""
        if not isinstance(code, str) or not code.startswith("wgr_") or len(code) > 200:
            raise InvalidRecovery("invalid recovery code")
        candidate = _digest(code)
        rows = await self.auth.read(
            "MATCH (r:RecoveryCode) RETURN r.person_id AS person_id, r.code_hash AS code_hash"
        )
        owner = None
        for row in rows:  # no early exit: every stored hash is compared
            if hmac.compare_digest(candidate, row["code_hash"]):
                owner = row["person_id"]
        if owner is None:
            raise InvalidRecovery("invalid recovery code")
        try:
            person = await self._require_live_admin(owner)
        except Forbidden:
            raise InvalidRecovery("invalid recovery code") from None
        token = "wgt_" + secrets.token_urlsafe(32)
        replacement = _new_recovery_code()
        now = self.now()
        try:
            await self.auth.transaction(
                [
                    (
                        (
                            "MATCH (r:RecoveryCode {person_id: $person, code_hash: $old}) "
                            "SET r.code_hash = $new, r.created_at = $now "
                            "RETURN r.person_id AS person_id"
                        ),
                        {
                            "person": owner,
                            "old": candidate,
                            "new": _digest(replacement),
                            "now": now,
                        },
                    ),
                    _new_token_statement(owner, token, now),
                ],
                guards={0: 1},
            )
        except GuardFailed:
            raise InvalidRecovery("invalid recovery code") from None
        return Member(owner, True, bool(person["guest"])), token, replacement

    async def create_feed(self, person_id: str) -> str:
        people = await self.household.read(
            "MATCH (p:Person {id: $id}) RETURN p.has_agent AS has_agent", {"id": person_id}
        )
        if not people or not people[0].get("has_agent", False):
            raise Unauthenticated("unauthenticated")
        token = "wgc_" + secrets.token_urlsafe(32)
        now = self.now()
        await self.auth.transaction(
            [
                (
                    "MATCH (f:Feed {person_id: $person_id}) WHERE f.revoked_at IS NULL SET f.revoked_at = $now",
                    {"person_id": person_id, "now": now},
                ),
                (
                    "CREATE (f:Feed {id: $id, person_id: $person_id, token_hash: $hash, created_at: $now, revoked_at: NULL})",
                    {
                        "id": secrets.token_hex(16),
                        "person_id": person_id,
                        "hash": _digest(token),
                        "now": now,
                    },
                ),
            ]
        )
        return token

    async def feed_person(self, token: str) -> str:
        if not isinstance(token, str) or not token.startswith("wgc_"):
            raise Unauthenticated("unauthenticated")
        rows = await self.auth.read(
            "MATCH (f:Feed {token_hash: $hash}) WHERE f.revoked_at IS NULL RETURN f.person_id AS person_id",
            {"hash": _digest(token)},
        )
        if rows:
            people = await self.household.read(
                "MATCH (p:Person {id: $id}) RETURN p.has_agent AS has_agent",
                {"id": rows[0]["person_id"]},
            )
            if people and people[0].get("has_agent", False):
                return rows[0]["person_id"]
        raise Unauthenticated("unauthenticated")

    async def revoke_feed(self, person_id: str) -> None:
        await self.auth.write(
            "MATCH (f:Feed {person_id: $person_id}) WHERE f.revoked_at IS NULL SET f.revoked_at = $now",
            {"person_id": person_id, "now": self.now()},
        )

    async def create_google_state(self, person_id: str) -> str:
        state = secrets.token_urlsafe(32)
        await self.auth.write(
            "CREATE (:GoogleState {state_hash: $hash, person_id: $person, "
            "expires_at: $expires, used_at: NULL})",
            {
                "hash": _digest(state),
                "person": person_id,
                "expires": self.now() + timedelta(minutes=10),
            },
        )
        return state

    async def consume_google_state(self, state: str) -> str:
        now = self.now()
        marker = secrets.token_hex(16)
        try:
            await self.auth.transaction(
                [
                    (
                        (
                            "MATCH (s:GoogleState {state_hash: $hash}) "
                            "WHERE s.used_at IS NULL AND s.expires_at > $now "
                            "SET s.used_at = $now, s.marker = $marker RETURN s.person_id AS person_id"
                        ),
                        {"hash": _digest(state), "now": now, "marker": marker},
                    )
                ],
                guards={0: 1},
            )
        except GuardFailed as exc:
            raise Unauthenticated("invalid OAuth state") from exc
        rows = await self.auth.read(
            "MATCH (s:GoogleState {marker: $marker}) RETURN s.person_id AS person_id",
            {"marker": marker},
        )
        person_id = rows[0]["person_id"]
        people = await self.household.read(
            "MATCH (p:Person {id: $id}) RETURN p.has_agent AS has_agent", {"id": person_id}
        )
        if not people or not people[0]["has_agent"]:
            raise Unauthenticated("invalid OAuth state")
        return person_id

    async def google_link(self, person_id: str) -> dict | None:
        rows = await self.auth.read(
            "MATCH (g:GoogleLink {person_id: $person}) WHERE g.removed_at IS NULL "
            "RETURN g.refresh_token_sealed AS refresh_token_sealed, g.calendar_id AS calendar_id",
            {"person": person_id},
        )
        return rows[0] if rows else None

    async def save_google_link(self, person_id: str, sealed: str, calendar_id: str) -> None:
        await self.auth.write(
            "MERGE (g:GoogleLink {person_id: $person}) "
            "SET g.refresh_token_sealed = $sealed, g.calendar_id = $calendar, "
            "g.connected_at = $now, g.removed_at = NULL",
            {"person": person_id, "sealed": sealed, "calendar": calendar_id, "now": self.now()},
        )

    async def remove_google_link(self, person_id: str) -> None:
        await self.auth.write(
            "MATCH (g:GoogleLink {person_id: $person}) "
            "SET g.removed_at = $now, g.refresh_token_sealed = NULL",
            {"person": person_id, "now": self.now()},
        )

    async def remove_all_google_links(self) -> None:
        await self.auth.write(
            "MATCH (g:GoogleLink) SET g.removed_at = $now, g.refresh_token_sealed = NULL",
            {"now": self.now()},
        )

    async def issue_setup_code(self) -> str:
        code = "wgs_" + secrets.token_urlsafe(32)
        now = self.now()
        await self.auth.transaction(
            [
                (
                    "MATCH (s:SetupCode) WHERE s.used_at IS NULL AND s.replaced_at IS NULL SET s.replaced_at = $now",
                    {"now": now},
                ),
                (
                    "CREATE (:SetupCode {id: $id, code_hash: $hash, created_at: $now, used_at: NULL, replaced_at: NULL})",
                    {"id": secrets.token_hex(16), "hash": _digest(code), "now": now},
                ),
            ]
        )
        return code

    async def save_calendar_link(self, person_id: str, sealed: str, host: str) -> None:
        await self.auth.write(
            "MERGE (l:CalendarLink {person_id: $person}) "
            "SET l.url_sealed = $sealed, l.host = $host, l.connected_at = $now, "
            "l.last_synced_at = $now, l.last_error = NULL, l.removed_at = NULL",
            {"person": person_id, "sealed": sealed, "host": host, "now": self.now()},
        )

    async def calendar_link(self, person_id: str) -> dict | None:
        rows = await self.auth.read(
            "MATCH (l:CalendarLink {person_id: $person}) WHERE l.removed_at IS NULL "
            "RETURN l.url_sealed AS url_sealed, l.host AS host, "
            "l.last_synced_at AS last_synced_at, l.last_error AS last_error",
            {"person": person_id},
        )
        return rows[0] if rows else None

    async def record_calendar_sync(self, person_id: str, error: str | None) -> None:
        await self.auth.write(
            "MATCH (l:CalendarLink {person_id: $person}) WHERE l.removed_at IS NULL "
            "SET l.last_error = $error " + (", l.last_synced_at = $now" if error is None else ""),
            {"person": person_id, "error": error, "now": self.now()},
        )

    async def remove_calendar_link(self, person_id: str) -> None:
        await self.auth.write(
            "MATCH (l:CalendarLink {person_id: $person}) "
            "SET l.removed_at = $now, l.url_sealed = NULL",
            {"person": person_id, "now": self.now()},
        )

    async def calendar_link_removed_at(self, person_id: str):
        """When this person's calendar link was removed, or None."""
        rows = await self.auth.read(
            "MATCH (l:CalendarLink {person_id: $person}) RETURN l.removed_at AS removed_at",
            {"person": person_id},
        )
        return rows[0]["removed_at"] if rows else None

    async def calendar_link_people(self) -> list[str]:
        rows = await self.auth.read(
            "MATCH (l:CalendarLink) WHERE l.removed_at IS NULL "
            "RETURN l.person_id AS person_id ORDER BY l.person_id"
        )
        return [row["person_id"] for row in rows]

    async def consume_setup_code(self, code: str) -> None:
        rows = await self.auth.read(
            "MATCH (s:SetupCode) WHERE s.used_at IS NULL AND s.replaced_at IS NULL "
            "RETURN s.id AS id, s.code_hash AS code_hash ORDER BY s.created_at DESC LIMIT 1"
        )
        digest = _digest(code)
        expected = rows[0]["code_hash"] if rows else "0" * 64
        if not hmac.compare_digest(digest, expected) or not rows:
            raise Unauthenticated("invalid setup code")
        try:
            await self.auth.transaction(
                [
                    (
                        (
                            "MATCH (s:SetupCode {id: $id, code_hash: $hash}) "
                            "WHERE s.used_at IS NULL AND s.replaced_at IS NULL "
                            "SET s.used_at = $now RETURN s.id AS id"
                        ),
                        {"id": rows[0]["id"], "hash": digest, "now": self.now()},
                    )
                ],
                guards={0: 1},
            )
        except GuardFailed as exc:
            raise Unauthenticated("invalid setup code") from exc

    async def mint_token(self, person_id: str) -> tuple[Member, str]:
        rows = await self.household.read(
            "MATCH (p:Person {id: $id}) RETURN p.has_agent AS has_agent, p.admin AS admin, p.guest AS guest",
            {"id": person_id},
        )
        if not rows or not rows[0]["has_agent"]:
            raise Unauthenticated("unauthenticated")
        token = "wgt_" + secrets.token_urlsafe(32)
        await self.auth.write(*_new_token_statement(person_id, token, self.now()))
        return Member(person_id, bool(rows[0]["admin"]), bool(rows[0]["guest"])), token

    async def joined_ids(self) -> set[str]:
        """Everyone admitted to this household, signed in or not; a household reset forgets them."""
        rows = await self.auth.read(
            "MATCH (t:Token) WHERE coalesce(t.household_reset, false) = false "
            "RETURN DISTINCT t.person_id AS person_id"
        )
        return {r["person_id"] for r in rows}

    async def invite_states(self) -> dict[str, str]:
        """Per invited person: "waiting" while an unused invite can still be used, else "expired"."""
        rows = await self.auth.read(
            "MATCH (i:Invite) WHERE coalesce(i.household_reset, false) = false "
            "RETURN i.person_id AS person_id, i.used_at AS used_at, i.expires_at AS expires_at"
        )
        now = self.now()
        states: dict[str, str] = {}
        for row in rows:
            if row["used_at"] is None and _as_datetime(row["expires_at"]) > now:
                states[row["person_id"]] = "waiting"
            else:
                states.setdefault(row["person_id"], "expired")
        return states

    async def signed_in_ids(self) -> set[str]:
        rows = await self.auth.read(
            "MATCH (t:Token) WHERE t.revoked_at IS NULL "
            "RETURN t.person_id AS person_id, t.created_at AS created_at, t.expires_at AS expires_at"
        )
        now = self.now()
        return {
            row["person_id"]
            for row in rows
            if _token_expiry(_as_datetime(row["created_at"]), _as_datetime(row["expires_at"])) > now
        }

    async def revoke_all(self) -> None:
        await self.auth.transaction(
            [
                (
                    "MATCH (t:Token) WHERE t.revoked_at IS NULL SET t.revoked_at = $now",
                    {"now": self.now()},
                ),
                # Old tokens stay for the record but no longer count as joined: slugs get reused.
                ("MATCH (t:Token) SET t.household_reset = true", {}),
                ("MATCH (i:Invite) SET i.household_reset = true", {}),
                (
                    "MATCH (i:Invite) WHERE i.used_at IS NULL SET i.used_at = $now",
                    {"now": self.now()},
                ),
                (
                    "MATCH (f:Feed) WHERE f.revoked_at IS NULL SET f.revoked_at = $now",
                    {"now": self.now()},
                ),
                # A recovery code names a person id; the next household may reuse the id.
                ("MATCH (r:RecoveryCode) DELETE r", {}),
                (
                    "MATCH (l:CalendarLink) SET l.removed_at = $now, l.url_sealed = NULL",
                    {"now": self.now()},
                ),
            ]
        )

    async def revoke_tokens(self, person_id: str) -> int:
        rows = await self.auth.read(
            "MATCH (t:Token {person_id: $person}) WHERE t.revoked_at IS NULL RETURN count(t) AS n",
            {"person": person_id},
        )
        now = self.now()
        await self.auth.transaction(
            [
                (
                    "MATCH (t:Token {person_id: $person}) WHERE t.revoked_at IS NULL SET t.revoked_at = $now",
                    {"person": person_id, "now": now},
                ),
                (END_INVITES, {"person": person_id, "now": now}),
                (
                    "MATCH (f:Feed {person_id: $person}) WHERE f.revoked_at IS NULL SET f.revoked_at = $now",
                    {"person": person_id, "now": now},
                ),
            ]
        )
        return rows[0]["n"]
