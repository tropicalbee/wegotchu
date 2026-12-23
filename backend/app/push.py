"""Web Push: tell a closed app that something waits, in fixed words only (ADR-011)."""

import asyncio
import hashlib
import json
import logging
import os
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from pathlib import Path
from urllib.parse import urlsplit

import http_ece
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid02

from .config import PUSH_TIMEOUT_S, PUSH_TTL_S
from .net import FetchError, normalize_calendar_url, post_public

log = logging.getLogger(__name__)

# The only words that ever leave: never a name, a title or a time.
WORDS = {
    "approval_requested": "Someone could use a hand",
    "approval_reminder": "Someone is still waiting for your answer",
    "plan_applied": "A plan is settled",
}
HOSTS = ("fcm.googleapis.com",)
HOST_SUFFIXES = (".push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")
BAD_SUBSCRIPTION = "That is not an address of a known push service."


class BadSubscription(ValueError):
    pass


def _b64(data: bytes) -> str:
    return urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def _address_id(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


def check_subscription(subscription: dict) -> dict:
    """The endpoint and keys of a browser subscription, or BadSubscription."""
    try:
        endpoint = subscription["endpoint"]
        if not endpoint.startswith("https://"):
            raise ValueError
        normalize_calendar_url(endpoint)  # length, control characters, sign-in details
        parts = urlsplit(endpoint)
        host = parts.hostname or ""
        if parts.port not in (None, 443) or "\\" in endpoint:
            raise ValueError
        if host not in HOSTS and not host.endswith(HOST_SUFFIXES):
            raise ValueError
        p256dh, auth = subscription["keys"]["p256dh"], subscription["keys"]["auth"]
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _unb64(p256dh))
        if len(_unb64(p256dh)) != 65 or len(_unb64(auth)) != 16:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, FetchError):
        raise BadSubscription(BAD_SUBSCRIPTION) from None
    return {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}


def _vapid(keys_dir: Path) -> Vapid02:
    """This server's signing key, made once. Losing it only means subscribing again."""
    path = Path(keys_dir) / "vapid.pem"
    if not path.is_file():
        fresh = Vapid02()
        fresh.generate_keys()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(fresh.private_pem())
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return Vapid02.from_file(str(path))


class Push:
    def __init__(self, auth, keys, contact: str, *, transport=None, resolver=None):
        self.auth = auth
        self.keys = keys
        self.transport = transport
        self.resolver = resolver
        # A push service wants a way to reach the sender; the placeholder names nobody.
        self.contact = contact if contact.startswith("https://") else "mailto:wegotchu@example.com"
        self._key = _vapid(keys.key_dir)
        self.public_key = _b64(_point(self._key.public_key))
        self.tasks: set[asyncio.Task] = set()

    async def subscribe(self, person_id: str, token_id: str, subscription: dict) -> None:
        """One address per sign-in; an address already known moves to this person."""
        value = check_subscription(subscription)
        address = _address_id(value["endpoint"])
        await self.auth.auth.transaction(
            [
                (
                    (
                        "MATCH (a:PushAddress {token_id: $token}) WHERE a.id <> $id "
                        "SET a.sealed = NULL"
                    ),
                    {"token": token_id, "id": address},
                ),
                (
                    (
                        "MERGE (a:PushAddress {id: $id}) SET a.person_id = $person, "
                        "a.token_id = $token, a.sealed = $sealed"
                    ),
                    {
                        "id": address,
                        "person": person_id,
                        "token": token_id,
                        "sealed": self.keys.seal(person_id, json.dumps(value)),
                    },
                ),
            ]
        )

    async def unsubscribe(self, person_id: str, endpoint: str) -> None:
        await self.auth.auth.write(
            "MATCH (a:PushAddress {id: $id, person_id: $person}) SET a.sealed = NULL",
            {"id": _address_id(endpoint), "person": person_id},
        )

    async def _addresses(self, person_id: str) -> list[dict]:
        """Addresses whose sign-in still works; signing out anywhere ends them with it."""
        live = await self.auth.live_token_ids(person_id)
        rows = await self.auth.auth.read(
            "MATCH (a:PushAddress {person_id: $person}) WHERE a.sealed IS NOT NULL "
            "RETURN a.id AS id, a.token_id AS token_id, a.sealed AS sealed",
            {"person": person_id},
        )
        return [row for row in rows if row["token_id"] in live]

    async def devices(self, person_id: str) -> int:
        return len(await self._addresses(person_id))

    def send(self, person_ids, kind: str) -> None:
        """Send in the background; the action that caused it never waits and never fails."""
        if kind not in WORDS:
            return
        task = asyncio.get_running_loop().create_task(self._send(sorted(set(person_ids)), kind))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _send(self, person_ids: list[str], kind: str) -> None:
        body = json.dumps({"body": WORDS[kind], "url": "/app"}).encode("utf-8")

        async def one(person_id, row):
            try:
                async with asyncio.timeout(PUSH_TIMEOUT_S):
                    await self._post(person_id, row, body)
            except Exception as err:  # noqa: BLE001 - class name only: the address is secret
                log.warning("push failed (%s)", type(err).__name__)

        try:
            targets = [(p, row) for p in person_ids for row in await self._addresses(p)]
        except Exception as err:  # noqa: BLE001
            log.warning("push failed (%s)", type(err).__name__)
            return
        await asyncio.gather(*(one(p, row) for p, row in targets))

    async def _post(self, person_id: str, row: dict, body: bytes) -> None:
        value = json.loads(self.keys.unseal(person_id, row["sealed"]))
        endpoint = value["endpoint"]
        sealed = http_ece.encrypt(
            body,
            salt=os.urandom(16),
            private_key=ec.generate_private_key(ec.SECP256R1()),
            dh=_unb64(value["keys"]["p256dh"]),
            auth_secret=_unb64(value["keys"]["auth"]),
            version="aes128gcm",
        )
        parts = urlsplit(endpoint)
        headers = self._key.sign(
            {
                "aud": f"https://{parts.netloc}",
                "exp": int(time.time()) + 12 * 3600,
                "sub": self.contact,
            }
        )
        headers |= {
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            "TTL": str(PUSH_TTL_S),
        }
        status = await post_public(
            endpoint, sealed, headers, transport=self.transport, resolver=self.resolver
        )
        if status in (404, 410):
            await self.auth.auth.write(
                "MATCH (a:PushAddress {id: $id}) SET a.sealed = NULL", {"id": row["id"]}
            )

    async def close(self) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
