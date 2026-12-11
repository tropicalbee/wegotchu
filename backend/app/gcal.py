"""Optional OAuth sync to a member-owned secondary Google calendar."""

import asyncio
import logging
from urllib.parse import quote, urlencode

import httpx
from icalendar import Calendar

from .ingest.ics import export_calendar

GOOGLE_SCOPE = "https://www.googleapis.com/auth/calendar.app.created"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CALENDAR_URL = "https://www.googleapis.com/calendar/v3/calendars"
log = logging.getLogger(__name__)


class GoogleCalendar:
    def __init__(self, settings, auth, household, keys, *, transport=None):
        self.settings = settings
        self.auth = auth
        self.household = household
        self.keys = keys
        self.client = httpx.AsyncClient(transport=transport, timeout=15)
        self._locks: dict[str, asyncio.Lock] = {}

    @property
    def configured(self) -> bool:
        return bool(self.settings.google_client_id)

    def _lock(self, person_id: str) -> asyncio.Lock:
        return self._locks.setdefault(person_id, asyncio.Lock())

    async def close(self) -> None:
        await self.client.aclose()

    async def connect(self, person_id: str) -> str:
        state = await self.auth.create_google_state(person_id)
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
            {
                "client_id": self.settings.google_client_id,
                "redirect_uri": self.settings.google_redirect_uri,
                "response_type": "code",
                "scope": GOOGLE_SCOPE,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
            }
        )

    async def _token(self, data: dict) -> dict:
        response = await self.client.post(
            TOKEN_URL,
            data={
                **data,
                "client_id": self.settings.google_client_id,
                "client_secret": self.settings.google_client_secret,
            },
        )
        response.raise_for_status()
        return response.json()

    async def callback(self, code: str, state: str) -> None:
        person_id = await self.auth.consume_google_state(state)
        async with self._lock(person_id):
            token = await self._token(
                {
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": self.settings.google_redirect_uri,
                }
            )
            previous = await self.auth.google_link(person_id)
            refresh = token.get("refresh_token")
            if not refresh:
                if previous is None:
                    raise ValueError("Google did not issue an offline credential")
                refresh = self.keys.unseal(person_id, previous["refresh_token_sealed"])
            if previous:
                calendar_id = previous["calendar_id"]
            else:
                response = await self.client.post(
                    CALENDAR_URL,
                    headers={"Authorization": f"Bearer {token['access_token']}"},
                    json={"summary": "wegotchu"},
                )
                response.raise_for_status()
                calendar_id = response.json()["id"]
            await self.auth.save_google_link(
                person_id, self.keys.seal(person_id, refresh), calendar_id
            )
            await self.auth.auth.flush()

    async def connected(self, person_id: str) -> bool:
        return self.configured and await self.auth.google_link(person_id) is not None

    async def disconnect(self, person_id: str) -> None:
        async with self._lock(person_id):
            link = await self.auth.google_link(person_id)
            if link is None:
                return
            try:
                refresh = self.keys.unseal(person_id, link["refresh_token_sealed"])
                response = await self.client.post(REVOKE_URL, data={"token": refresh})
                response.raise_for_status()
            except Exception:  # noqa: BLE001 - optional Google failures never fail apply
                log.warning("Google disconnect failed; local connection removed")
            finally:
                await self.auth.remove_google_link(person_id)
                await self.auth.auth.flush()

    async def sync_person(self, person_id: str) -> None:
        if not self.configured:
            return
        try:
            async with self._lock(person_id):
                link = await self.auth.google_link(person_id)
                if link is None:
                    return
                refresh = self.keys.unseal(person_id, link["refresh_token_sealed"])
                token = await self._token({"grant_type": "refresh_token", "refresh_token": refresh})
                headers = {"Authorization": f"Bearer {token['access_token']}"}
                events_url = f"{CALENDAR_URL}/{quote(link['calendar_id'], safe='')}/events"
                calendar = Calendar.from_ical(
                    await export_calendar(
                        self.household, person_id, viewer_id=person_id, keys=self.keys
                    )
                )
                for event in calendar.walk("VEVENT"):
                    uid = str(event["UID"])
                    payload = {
                        "iCalUID": uid,
                        "summary": str(event["SUMMARY"]),
                        "start": {"dateTime": event.decoded("DTSTART").isoformat()},
                        "end": {"dateTime": event.decoded("DTEND").isoformat()},
                    }
                    if event.get("LOCATION"):
                        payload["location"] = str(event["LOCATION"])
                    # Google event IDs and iCalUIDs are different. Find an existing
                    # import by UID so a second sync changes it rather than duplicating it.
                    existing = await self.client.get(
                        events_url, headers=headers, params={"iCalUID": uid, "maxResults": 1}
                    )
                    existing.raise_for_status()
                    items = existing.json().get("items", [])
                    if items:
                        response = await self.client.put(
                            f"{events_url}/{quote(items[0]['id'], safe='')}",
                            headers=headers,
                            json=payload,
                        )
                    else:
                        response = await self.client.post(
                            f"{events_url}/import",
                            headers=headers,
                            json=payload,
                        )
                    response.raise_for_status()
        except Exception:  # noqa: BLE001 - optional sync cannot fail household apply
            # Exception messages and request URLs may carry OAuth credentials.
            log.warning("Google calendar sync failed; household plan remains applied")
