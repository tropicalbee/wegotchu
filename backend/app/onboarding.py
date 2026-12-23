"""Household setup, people, places and sealed personal notes."""

import asyncio
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .auth.tokens import Unauthenticated, utc_now
from .config import GUEST_TTL_HOURS

# Without a saved timezone the household clock stays on the seed day, so the demo never closes.
SEED_NOW = datetime(2026, 12, 15, 6, 0, tzinfo=ZoneInfo("America/Los_Angeles"))


class OnboardingError(ValueError):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status


def setup_link(app_url: str, code: str) -> str:
    """The first-run link a family opens; the code rides in the fragment, never a request."""
    return f"{app_url.rstrip('/')}/app/start#setup={code}"


def slug(name: str, fallback="person") -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")[:48] or fallback


class Onboarding:
    def __init__(self, household, auth, registry, keys, data_dir, now=utc_now):
        self.household = household
        self.auth = auth
        self.registry = registry
        self.keys = keys
        self.data_dir = Path(data_dir)
        self.now = now
        self.demo_guests = False
        self._timezone = None
        self._lock = asyncio.Lock()

    async def load(self):
        rows = await self.household.read(
            "MATCH (h:Household {id: 'household'}) RETURN h.timezone AS timezone"
        )
        self._timezone = rows[0]["timezone"] if rows else None

    def household_zone(self) -> ZoneInfo:
        return ZoneInfo(self._timezone or "America/Los_Angeles")

    def household_now(self) -> datetime:
        """The household's clock: real time in its zone, or the pinned seed instant without one."""
        if self._timezone:
            return self.now().astimezone(self.household_zone())
        return SEED_NOW

    def household_day(self) -> date:
        return self.household_now().astimezone(self.household_zone()).date()

    async def status(self) -> dict:
        rows = await self.household.read("MATCH (p:Person) RETURN count(p) AS n")
        names = await self.household.read(
            "MATCH (h:Household {id: 'household'}) RETURN h.name AS name"
        )
        return {
            "state": "ready" if rows[0]["n"] else "empty",
            "household_name": names[0]["name"] if names else None,
        }

    async def issue_setup_code(self) -> str:
        return await self.auth.issue_setup_code()

    async def issue_setup_link(self, app_url: str) -> str:
        return setup_link(app_url, await self.issue_setup_code())

    async def setup(self, code, household_name, timezone, you):
        async with self._lock:
            if (await self.status())["state"] != "empty":
                raise OnboardingError(409, "household is already set up")
            try:
                ZoneInfo(timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise OnboardingError(422, "unknown timezone") from None
            try:
                await self.auth.consume_setup_code(code)
            except Unauthenticated:
                raise OnboardingError(401, "invalid setup code") from None
            person = await self._create_person(
                {**you, "is_dependent": False, "has_agent": True},
                admin=True,
                household_name=household_name,
                timezone=timezone,
            )
            self._timezone = timezone
            return await self.auth.mint_token(person["person"]["id"])

    async def _people(self):
        return await self.household.read(
            "MATCH (p:Person) RETURN p.id AS id, p.name AS name, p.role AS role, p.seq AS seq, "
            "p.has_agent AS has_agent, p.is_dependent AS is_dependent, p.can_drive AS can_drive, p.guest AS guest, p.guest_since AS guest_since, p.admin AS admin"
        )

    async def _person(self, person_id):
        rows = [p for p in await self._people() if p["id"] == person_id]
        if not rows:
            raise OnboardingError(404, "unknown person")
        return rows[0]

    async def _unique_person_id(self, name):
        used = {p["id"] for p in await self._people()}
        base = slug(name)
        candidate, n = base, 2
        while (
            candidate in used
            or (self.data_dir / "private" / candidate).exists()
            or self.keys.has_key(candidate)
        ):
            candidate = f"{base}-{n}"
            n += 1
        return candidate

    async def _unique_place_id(self, name):
        used = {p["id"] for p in (await self.places())["places"]}
        base = slug(name, "place")
        if base.startswith("import-"):
            base = "place-" + base
        candidate, n = base, 2
        while candidate in used:
            candidate = f"{base}-{n}"
            n += 1
        return candidate

    async def _create_person(
        self,
        body,
        *,
        admin=False,
        household_name=None,
        timezone=None,
        guest=False,
        guest_since=None,
    ):
        people = await self._people()
        if len(people) >= 30:
            raise OnboardingError(422, "household has reached 30 people")
        dependent = bool(body.get("is_dependent", False))
        has_work = body.get("has_work")
        has_work = (not dependent and not guest) if has_work is None else has_work
        if dependent and has_work:
            raise OnboardingError(422, "a dependent cannot have a work place")
        has_agent = bool(body.get("has_agent", True)) and not dependent
        known = {p["id"] for p in people}
        cares_for = body.get("cares_for", [])
        cared_for_by = body.get("cared_for_by", [])
        if any(pid not in known for pid in [*cares_for, *cared_for_by]):
            raise OnboardingError(422, "unknown person in care relationship")
        person_id = await self._unique_person_id(body["name"])
        person = {
            "id": person_id,
            "name": body["name"],
            "role": body.get("role", ""),
            "can_drive": body.get("can_drive", False),
            "is_dependent": dependent,
            "has_agent": has_agent,
            "has_work": bool(has_work),
            "admin": admin,
            "guest": guest,
            "seq": max((p["seq"] or 0 for p in people), default=-1) + 1,
        }
        if guest:
            person["guest_since"] = guest_since
        statements = [("CREATE (p:Person) SET p = $person", {"person": person})]
        if household_name is not None:
            statements.append(
                (
                    "CREATE (:Household {id: 'household', name: $name, timezone: $timezone, created_at: $now})",
                    {"name": household_name, "timezone": timezone, "now": self.now()},
                )
            )
        if has_work:
            work_id = await self._unique_place_id(person_id + "-work")
            statements.append(
                (
                    "CREATE (:Location {id: $id, name: $name, owner_id: $owner, work: true})",
                    {"id": work_id, "name": body["name"] + "'s work", "owner": person_id},
                )
            )
        for target in cares_for:
            statements.append(
                (
                    "MATCH (a:Person {id: $a}), (b:Person {id: $b}) MERGE (a)-[:CARES_FOR]->(b)",
                    {"a": person_id, "b": target},
                )
            )
        for source in cared_for_by:
            statements.append(
                (
                    "MATCH (a:Person {id: $a}), (b:Person {id: $b}) MERGE (a)-[:CARES_FOR]->(b)",
                    {"a": source, "b": person_id},
                )
            )
        await self.household.transaction(statements)
        if has_agent:
            await self.registry.open(person_id)
        invite = (
            await self.auth.create_invite(person_id)
            if has_agent and not admin and not guest
            else None
        )
        return {"person": person, "invite_code": invite}

    async def add_person(self, body):
        async with self._lock:
            return await self._create_person(body)

    async def person_for_edit(self, member, person_id):
        if not member.admin and member.person_id != person_id:
            raise OnboardingError(403, "person scope denied")
        return await self._person(person_id)

    async def update_person(self, member, person_id, patch):
        await self.person_for_edit(member, person_id)
        patch = dict(patch)
        proxy_id = patch.pop("proxy_id", None)
        if set(patch) - {"name", "role", "can_drive"}:
            raise OnboardingError(422, "person properties are fixed at creation")
        if proxy_id is not None:
            if not member.admin:
                raise OnboardingError(403, "person scope denied")
            if proxy_id:
                await self._check_proxy(person_id, proxy_id)
        statements = []
        if patch:
            statements.append(
                (
                    "MATCH (p:Person {id: $id}) SET p += $patch",
                    {"id": person_id, "patch": patch},
                )
            )
        if proxy_id is not None:
            statements.append(
                ("MATCH (:Person)-[d:DECIDES_FOR]->(:Person {id: $id}) DELETE d", {"id": person_id})
            )
            if proxy_id:
                statements.append(
                    (
                        (
                            "MATCH (a:Person {id: $proxy}), (b:Person {id: $id}) "
                            "CREATE (a)-[:DECIDES_FOR]->(b)"
                        ),
                        {"proxy": proxy_id, "id": person_id},
                    )
                )
        if statements:
            await self.household.transaction(statements)
        return await self._person(person_id)

    async def _check_proxy(self, person_id, proxy_id):
        """A proxy is a joined adult (live token, agent, not a guest) other than the person."""
        proxy = next((p for p in await self._people() if p["id"] == proxy_id), None)
        if (
            proxy is None
            or proxy_id == person_id
            or proxy["is_dependent"]
            or proxy["guest"]
            or not proxy["has_agent"]
            or not await self.auth.has_live_token(proxy_id)
        ):
            raise OnboardingError(422, "proxy must be a joined adult other than this person")

    async def work_place(self, person_id):
        rows = await self.household.read(
            "MATCH (l:Location {owner_id: $owner, work: true}) RETURN l.id AS id LIMIT 1",
            {"owner": person_id},
        )
        return rows[0]["id"] if rows else None

    async def add_place(self, member, name, owner_id=None):
        async with self._lock:
            place, statements = await self._place_statements(member, name, owner_id)
            await self.household.transaction(statements)
            return place

    async def check_place_owner(self, member, owner_id):
        if owner_id is not None:
            await self._person(owner_id)
            if owner_id != member.person_id and not member.admin:
                raise OnboardingError(403, "place scope denied")

    async def _place_statements(self, member, name, owner_id=None):
        await self.check_place_owner(member, owner_id)
        existing = (await self.places())["places"]
        if owner_id is None and any(
            p["owner_id"] is None
            and not p["id"].startswith("import-")
            and p["name"].casefold() == name.casefold()
            for p in existing
        ):
            raise OnboardingError(409, "shared place already exists")
        place = {"id": await self._unique_place_id(name), "name": name, "owner_id": owner_id}
        return place, [("CREATE (l:Location) SET l = $place", {"place": place})]

    async def rename_place(self, member, place_id, name):
        async with self._lock:
            return await self._rename_place(member, place_id, name)

    async def place_for_edit(self, member, place_id):
        places = {p["id"]: p for p in (await self.places())["places"]}
        if place_id not in places:
            raise OnboardingError(404, "unknown place")
        place = places[place_id]
        if not member.admin and place["owner_id"] != member.person_id:
            raise OnboardingError(403, "place scope denied")
        return place

    async def _rename_place(self, member, place_id, name):
        place = await self.place_for_edit(member, place_id)
        places = {p["id"]: p for p in (await self.places())["places"]}
        if place["owner_id"] is None and any(
            p["id"] != place_id
            and p["owner_id"] is None
            and p["name"].casefold() == name.casefold()
            for p in places.values()
        ):
            raise OnboardingError(409, "shared place already exists")
        await self.household.write(
            "MATCH (l:Location {id: $id}) SET l.name = $name", {"id": place_id, "name": name}
        )
        return {**place, "name": name}

    async def set_travel(self, from_id, to_id, minutes):
        known = {p["id"] for p in (await self.places())["places"]}
        await self.household.transaction(self._travel_statements(from_id, to_id, minutes, known))
        return {"from_id": from_id, "to_id": to_id, "minutes": minutes}

    @staticmethod
    def _travel_statements(from_id, to_id, minutes, known):
        if from_id == to_id or not 1 <= minutes <= 600:
            raise OnboardingError(422, "travel requires distinct places and 1 to 600 minutes")
        if from_id not in known or to_id not in known:
            raise OnboardingError(404, "unknown place")
        return [
            (
                "MATCH (a:Location {id: $a}), (b:Location {id: $b}) MERGE (a)-[t:TRAVEL]->(b) SET t.minutes = $minutes",
                {"a": a, "b": b, "minutes": minutes},
            )
            for a, b in ((from_id, to_id), (to_id, from_id))
        ]

    async def place_from_import(self, member, name, travel):
        async with self._lock:
            rows = await self.household.read(
                "MATCH (c:Commitment)-[:AT]->(l:Location) "
                "WHERE l.id STARTS WITH 'import-' AND toLower(l.name) = toLower($name) "
                "AND ($admin OR c.owner_id = $person) "
                "RETURN DISTINCT l.id AS location_id, c.id AS commitment_id",
                {"name": name, "admin": member.admin, "person": member.person_id},
            )
            if not rows:
                raise OnboardingError(404, "unknown imported place")
            existing = (await self.places())["places"]
            if any(
                not p["id"].startswith("import-") and p["name"].casefold() == name.casefold()
                for p in existing
            ):
                raise OnboardingError(409, "place already exists")
            known = {p["id"] for p in existing if not p["id"].startswith("import-")}
            targets = [entry["to_id"] for entry in travel]
            if (
                not targets
                or len(set(targets)) != len(targets)
                or any(t not in known for t in targets)
            ):
                raise OnboardingError(422, "travel requires distinct known destination places")
            place, statements = await self._place_statements(member, name)
            known.add(place["id"])
            for entry in travel:
                statements.extend(
                    self._travel_statements(place["id"], entry["to_id"], entry["minutes"], known)
                )
            statements.append(
                (
                    (
                        "UNWIND $links AS link MATCH (c:Commitment {id: link.commitment_id})"
                        "-[old:AT]->(l:Location {id: link.location_id}), (p:Location {id: $place}) "
                        "WHERE $admin OR c.owner_id = $person "
                        "DELETE old MERGE (c)-[:AT]->(p) SET c.version = coalesce(c.version, 0) + 1 "
                        "RETURN DISTINCT c.id AS id"
                    ),
                    {
                        "links": rows,
                        "place": place["id"],
                        "admin": member.admin,
                        "person": member.person_id,
                    },
                )
            )
            linked_index = len(statements) - 1
            statements.append(
                (
                    (
                        "UNWIND $ids AS id MATCH (l:Location {id: id}) "
                        "OPTIONAL MATCH (l)-[r]-() WITH l, count(r) AS links "
                        "WHERE links = 0 DELETE l"
                    ),
                    {"ids": sorted({r["location_id"] for r in rows})},
                )
            )
            await self.household.transaction(statements, guards={linked_index: len(rows)})
            return {"place_id": place["id"], "linked": len(rows), "travel": len(travel)}

    async def places(self):
        places = await self.household.read(
            "MATCH (l:Location) WHERE l.name <> '' "  # events without a place share a nameless one
            "RETURN l.id AS id, l.name AS name, l.owner_id AS owner_id ORDER BY l.id"
        )
        travel = await self.household.read(
            "MATCH (a:Location)-[t:TRAVEL]->(b:Location) WHERE a.id < b.id "
            "RETURN a.id AS from_id, b.id AS to_id, t.minutes AS minutes ORDER BY a.id, b.id"
        )
        known = {place["id"] for place in places}
        travel = [t for t in travel if t["from_id"] in known and t["to_id"] in known]
        return {"places": places, "travel": travel}

    async def place_suggestions(self):
        names = {
            p["name"].casefold() for p in (await self.places())["places"] if p["owner_id"] is None
        }
        return {
            "suggestions": [
                {"name": name, "owner_id": None}
                for name in ("Home", "School", "Clinic", "Grocery", "Gym")
                if name.casefold() not in names
            ]
        }

    async def add_note(self, member, kind, text):
        async with self._lock:
            store = self.registry.get(member.person_id)
            if store is None:
                raise OnboardingError(409, "person has no private store")
            count = await store.read("MATCH (n) WHERE n:Preference OR n:Limit RETURN count(n) AS n")
            if count[0]["n"] >= 20:
                raise OnboardingError(409, "at most 20 private notes")
            if kind not in ("preference", "limit"):
                raise OnboardingError(422, "invalid note kind")
            note_id = uuid4().hex
            label = "Preference" if kind == "preference" else "Limit"
            query = f"CREATE (n:{label} {{id: $id, text: $text}}) SET " + (
                "n.weight = 1" if label == "Preference" else "n.kind = 'user'"
            )
            await store.write(query, {"id": note_id, "text": store.seal(text)})
            await store.flush()
            return {"id": note_id, "kind": kind, "text": text}

    async def remove_note(self, member, note_id):
        async with self._lock:
            # Only the caller's own store is ever opened, so another member's id is simply unknown.
            store = self.registry.get(member.person_id)
            match = "MATCH (n) WHERE (n:Preference OR n:Limit) AND n.id = $id"
            if store is None or not await store.read(f"{match} RETURN n.id AS id", {"id": note_id}):
                raise OnboardingError(404, "note not found")
            await store.write(f"{match} DETACH DELETE n", {"id": note_id})
            await store.flush()

    async def notes(self, member):
        store = self.registry.get(member.person_id)
        if store is None:
            return {"notes": []}
        rows = await store.read(
            "MATCH (n) WHERE n:Preference OR n:Limit RETURN n.id AS id, labels(n) AS labels, n.text AS text LIMIT 50"
        )
        return {
            "notes": [
                {
                    "id": r["id"],
                    "kind": "preference" if "Preference" in r["labels"] else "limit",
                    "text": r["text"],
                }
                for r in rows
            ]
        }

    async def _joined_people(self):
        joined = await self.auth.joined_ids()
        return [
            {**person, "joined": person["id"] in joined if person["has_agent"] else None}
            for person in await self._people()
        ]

    @staticmethod
    def _places_without_travel(places):
        travelled = {p[key] for p in places["travel"] for key in ("from_id", "to_id")}
        return [
            {"id": place["id"], "name": place["name"]}
            for place in places["places"]
            if place["id"] not in travelled
        ]

    async def admin_view(self, viewer_id):
        people = await self._joined_people()
        viewer = next((person for person in people if person["id"] == viewer_id), None)
        if viewer is None or not viewer["admin"]:
            raise OnboardingError(403, "admin required")
        signed_in = await self.auth.signed_in_ids()
        invites = await self.auth.invite_states()
        places = await self.places()
        families = await self.household.read(
            "MATCH (h:Household {id: 'household'}) RETURN h.name AS name"
        )
        return {
            "household_name": families[0]["name"] if families else None,
            "timezone": self.household_zone().key,
            "people": [
                {
                    "id": person["id"],
                    "name": person["name"],
                    "role": person["role"],
                    "is_dependent": person["is_dependent"],
                    "has_agent": person["has_agent"],
                    "can_drive": person["can_drive"],
                    "joined": person["joined"],
                    "signed_in": person["id"] in signed_in if person["has_agent"] else None,
                    "admin": person["admin"],
                    "you": person["id"] == viewer_id,
                    # Only for someone with a phone who has not joined.
                    "invite": invites.get(person["id"], "none")
                    if person["has_agent"] and not person["joined"]
                    else None,
                }
                for person in people
            ],
            "places_count": len(places["places"]),
            "places_without_travel": self._places_without_travel(places),
        }

    async def checklist(self):
        people = []
        for person in await self._joined_people():
            owned = await self.household.read(
                "MATCH (c:Commitment {owner_id: $owner}) RETURN c.id AS id, c.source AS source",
                {"owner": person["id"]},
            )
            linked = await self.household.read(
                "MATCH (:Commitment {owner_id: $owner})-[r:FOR|REQUIRES|DEPENDS_ON]->() RETURN count(r) AS n",
                {"owner": person["id"]},
            )
            confirmed = bool(linked[0]["n"])
            store = self.registry.get(person["id"])
            if person["has_agent"] and store is not None:
                constraints = await store.read("MATCH (c:Constraint) RETURN count(c) AS n")
                confirmed = confirmed or bool(constraints[0]["n"])
            people.append(
                {
                    "person_id": person["id"],
                    "name": person["name"],
                    "role": person["role"] or "",
                    "can_drive": bool(person["can_drive"]),
                    "has_agent": person["has_agent"],
                    "is_dependent": person["is_dependent"],
                    "joined": person["joined"],
                    "has_calendar": any(c["source"] in ("ics", "manual") for c in owned),
                    "builder_confirmed": confirmed if person["has_agent"] else None,
                }
            )
        places = await self.places()
        return {
            "people": people,
            "places_without_travel": self._places_without_travel(places),
        }

    async def guest(self, name, ip):
        if not self.demo_guests:
            raise OnboardingError(404, "guest admission is disabled")
        async with self._lock:
            people = await self._people()
            normalized = " ".join(name.casefold().split())
            if any(" ".join(p["name"].casefold().split()) == normalized for p in people):
                raise OnboardingError(409, "that name is taken")
            cutoff = self.now() - timedelta(hours=GUEST_TTL_HOURS)
            if (
                sum(
                    bool(p["guest"])
                    and (
                        not p["guest_since"]
                        or datetime.fromisoformat(str(p["guest_since"])) >= cutoff
                    )
                    for p in people
                )
                >= 20
            ):
                raise OnboardingError(409, "guest capacity reached")
            result = await self._create_person(
                {
                    "name": name,
                    "role": "guest",
                    "has_agent": True,
                    "can_drive": True,
                    "has_work": False,
                },
                guest=True,
                guest_since=self.now().isoformat(),
            )
            member, token = await self.auth.mint_token(result["person"]["id"])
            return {"token": token, "person_id": member.person_id}
