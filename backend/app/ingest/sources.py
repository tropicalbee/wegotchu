"""Member calendar sources share one privacy-aware, atomic ingest pipeline."""

import asyncio
import logging
import random
import re
import unicodedata
from dataclasses import asdict
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from icalendar import Calendar

from ..config import (
    BUSY_FIX,
    CALENDAR_FETCH_MAX_BYTES,
    CALENDAR_SYNC_CALLS_PER_HOUR,
    CALENDAR_SYNC_JITTER_S,
    CALENDAR_SYNC_MINUTES,
    CALENDAR_SYNC_WINDOW_S,
    MAX_IMPORT_OCCURRENCES,
    MAX_IMPORTS_DIR_BYTES,
    MAX_MANUAL_COMMITMENTS,
)
from ..graph.tombstone import tombstone_statements
from ..graph.visibility import conceal, reveal
from ..net import FetchError, fetch_calendar, normalize_calendar_url
from ..ratelimit import RateLimiter
from .ics import TooManyRepeats, expand_calendar, occurrence_ids

NOT_A_CALENDAR = "That file isn’t a calendar. Export it as .ics and try again."
CALENDAR_TOO_BIG = "That calendar is too big. The limit is 1 MB."
TOO_MANY_REPEATS = "That calendar has too many repeating events for us to read."

log = logging.getLogger(__name__)


def _imports_size(directory: Path) -> int:
    return sum(path.stat().st_size for path in directory.glob("*.ics") if path.is_file())


class SourceError(Exception):
    def __init__(self, status: int, detail: str):
        self.status = status
        self.detail = detail
        super().__init__(detail)


def _datetime(value):
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


class CalendarSources:
    def __init__(
        self,
        household,
        auth,
        onboarding,
        embedder,
        keys,
        imports_dir,
        lock,
        running,
        fetch=fetch_calendar,
    ):
        self.household = household
        self.auth = auth
        self.onboarding = onboarding
        self.embedder = embedder
        self.keys = keys
        self.imports_dir = Path(imports_dir)
        self.lock = lock
        self.running = running
        self.fetch = fetch
        self.limiter = RateLimiter()

    def _window(self):
        day = self.onboarding.household_day()
        zone = self.onboarding.household_zone()
        return datetime.combine(day, time.min, zone), datetime.combine(
            day + timedelta(days=7), time.min, zone
        )

    def _idle(self):
        if self.running():
            raise SourceError(409, BUSY_FIX)

    async def ingest(self, person_id, data: bytes, *, replace: bool, keep_copy: bool) -> dict:
        if replace:
            self._idle()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", person_id):
            raise SourceError(422, "person id cannot be used as an import filename")
        if len(data) > CALENDAR_FETCH_MAX_BYTES:
            raise SourceError(413, CALENDAR_TOO_BIG)
        try:
            calendar = Calendar.from_ical(data)
            if calendar.name != "VCALENDAR":
                raise ValueError
            records = await asyncio.to_thread(
                expand_calendar,
                data,
                person_id,
                self.onboarding.household_day(),
                days=7,
                default_tz=self.onboarding.household_zone(),
                skip_all_day=True,
            )
        except TooManyRepeats:
            raise SourceError(422, TOO_MANY_REPEATS) from None
        except Exception:  # noqa: BLE001 - parser errors must not expose private calendar text.
            raise SourceError(422, NOT_A_CALENDAR) from None
        if len(records) > MAX_IMPORT_OCCURRENCES:
            raise SourceError(422, TOO_MANY_REPEATS)
        async with self.lock:
            if replace:
                self._idle()
            known = await self.household.read(
                "MATCH (p:Person {id: $id}) RETURN p.id AS id", {"id": person_id}
            )
            if not known:
                raise SourceError(404, "unknown person")
            saved = await self.household.read(
                "MATCH (c:Commitment {owner_id: $id, source: 'ics'}) WHERE c.uid IN $uids "
                "RETURN c.id AS id, c.uid AS uid, c.start AS start, c.visibility AS visibility",
                {"id": person_id, "uids": sorted({record.uid for record in records})},
            )
            records = occurrence_ids(records, {row["id"]: _datetime(row["start"]) for row in saved})
            existing = await self.household.read(
                "MATCH (c:Commitment) WHERE c.id IN $ids "
                "OPTIONAL MATCH (c)-[:AT]->(l:Location) "
                "RETURN c.id AS id, c.owner_id AS owner_id, c.source AS source, c.visibility AS visibility, "
                "c.title AS title, c.title_sealed AS title_sealed, c.start AS start, c.end AS end, l.id AS location_id",
                {"ids": [record.id for record in records]},
            )
            if any(row["owner_id"] != person_id for row in existing):
                raise SourceError(422, "calendar ids belong to another person")
            if any(row["source"] != "ics" for row in existing):
                raise SourceError(422, "calendar ids belong to another source")
            locations = await self.household.read(
                "MATCH (l:Location) RETURN l.id AS id, l.name AS name, l.owner_id AS owner_id"
            )
            locations = [
                loc for loc in locations if loc["owner_id"] is None or loc["owner_id"] == person_id
            ]
            location_ids = {str(loc["id"]).casefold(): loc["id"] for loc in locations}
            for loc in sorted(locations, key=lambda place: place["id"].startswith("import-")):
                location_ids.setdefault(str(loc["name"]).casefold(), loc["id"])
            own_work = await self.onboarding.work_place(person_id)
            if own_work:
                location_ids.update(work=own_work, office=own_work)
                for loc in locations:
                    if loc["id"] == own_work:
                        location_ids[loc["name"].casefold()] = own_work
            previous = {row["id"]: row for row in existing}
            # A new occurrence of a series with a private one stays private too.
            private_uids = {row["uid"] for row in saved if row["visibility"] == "busy_only"}
            busy = {
                record.id
                for record in records
                if (
                    previous[record.id]["visibility"] == "busy_only"
                    if record.id in previous
                    else record.uid in private_uids
                )
            }
            unknown_locations = []
            shown_titles = ["Busy" if record.id in busy else record.title for record in records]
            vectors = self.embedder.embed(shown_titles) if records else []
            rows = []
            for record, vector in zip(records, vectors, strict=True):
                old = previous.get(record.id)
                row = asdict(record)
                row["title_sealed"] = None
                if record.id in busy:
                    row["title"], row["title_sealed"] = conceal(self.keys, person_id, record.title)
                    row["visibility"] = "busy_only"
                key = (record.location_name or "").casefold()
                if key not in location_ids:
                    location_ids[key] = "import-" + uuid4().hex
                    if record.location_name:
                        unknown_locations.append(record.location_name)
                row["location_id"] = location_ids[key]
                unchanged = old and (
                    reveal(self.keys, person_id, old, person_id) == record.title
                    and _datetime(old["start"]) == record.start
                    and _datetime(old["end"]) == record.end
                    and old["location_id"] == row["location_id"]
                )
                if unchanged:
                    continue
                row.update(
                    start=record.start.isoformat(), end=record.end.isoformat(), embedding=vector
                )
                rows.append(row)
            start, end = self._window()
            removed = []
            if replace:
                removed = await self.household.read(
                    "MATCH (c:Commitment {owner_id: $person, source: 'ics'}) "
                    "WHERE c.start >= datetime($start) AND c.start < datetime($end) "
                    "AND NOT c.id IN $ids RETURN c.id AS id",
                    {
                        "person": person_id,
                        "start": start.isoformat(),
                        "end": end.isoformat(),
                        "ids": [record.id for record in records],
                    },
                )
            if keep_copy:
                size = await asyncio.to_thread(_imports_size, self.imports_dir)
                if size + len(data) > MAX_IMPORTS_DIR_BYTES:
                    raise SourceError(413, "import storage is full")
                self.imports_dir.mkdir(parents=True, exist_ok=True)
                filename = self.imports_dir / f"{person_id}-{datetime.now(UTC):%Y%m%dT%H%M%S%f}.ics"
                try:
                    with filename.open("xb") as output:
                        output.write(data)
                except FileExistsError:
                    raise SourceError(409, "import filename already exists; retry") from None
            statements = []
            if rows:
                statements.extend(
                    [
                        (
                            (
                                "UNWIND $rows AS row MERGE (c:Commitment {id: row.id}) "
                                "ON CREATE SET c.version=1 ON MATCH SET c.version=coalesce(c.version, 0)+1 "
                                "SET c.uid=row.uid, c.title=row.title, c.title_sealed=row.title_sealed, c.start=datetime(row.start), "
                                "c.end=datetime(row.end), c.owner_id=row.owner_id, c.kind=row.kind, "
                                "c.visibility=row.visibility, c.source='ics', c.emb=vector(row.embedding, 384, FLOAT32)"
                            ),
                            {"rows": rows},
                        ),
                        (
                            (
                                "UNWIND $rows AS row MATCH (p:Person {id: row.owner_id}), (c:Commitment {id: row.id}) "
                                "MERGE (p)-[:ATTENDS]->(c)"
                            ),
                            {"rows": rows},
                        ),
                        (
                            "UNWIND $rows AS row MATCH (c:Commitment {id: row.id}) OPTIONAL MATCH (c)-[old:AT]->() DELETE old",
                            {"rows": rows},
                        ),
                        (
                            (
                                "UNWIND $rows AS row MERGE (l:Location {id: row.location_id}) "
                                "ON CREATE SET l.name=row.location_name WITH row, l "
                                "MATCH (c:Commitment {id: row.id}) MERGE (c)-[:AT]->(l)"
                            ),
                            {"rows": rows},
                        ),
                    ]
                )
            if removed:
                statements.extend(
                    tombstone_statements([row["id"] for row in removed], datetime.now(UTC))
                )
            if statements:
                await self.household.transaction(statements)
            return {
                "imported": sum(row["id"] not in previous for row in rows),
                "updated": sum(row["id"] in previous for row in rows),
                "unknown_locations": unknown_locations,
                "removed": len(removed),
            }

    def _limit(self, person_id):
        self.limiter.hit(
            "calsync",
            person_id,
            limit=CALENDAR_SYNC_CALLS_PER_HOUR,
            window_s=CALENDAR_SYNC_WINDOW_S,
        )

    async def connect_link(self, person_id, raw_url) -> dict:
        self._limit(person_id)
        try:
            url = normalize_calendar_url(raw_url)
            data = await self.fetch(url)
        except FetchError as exc:
            raise SourceError(422, exc.message) from None
        except Exception:  # noqa: BLE001 - injected fetch errors must be reduced to safe fixed text.
            raise SourceError(422, FetchError("network").message) from None
        result = await self.ingest(person_id, data, replace=True, keep_copy=False)
        await self.auth.save_calendar_link(
            person_id, self.keys.seal(person_id, url), urlsplit(url).hostname
        )
        return result

    async def sync_link(self, person_id) -> dict:
        self._limit(person_id)
        return await self._sync_link(person_id)

    async def _sync_link(self, person_id) -> dict:
        link = await self.auth.calendar_link(person_id)
        if link is None:
            raise SourceError(404, "no calendar link")
        try:
            data = await self.fetch(self.keys.unseal(person_id, link["url_sealed"]))
            result = await self.ingest(person_id, data, replace=True, keep_copy=False)
        except FetchError as exc:
            await self.auth.record_calendar_sync(person_id, exc.message)
            raise SourceError(502, exc.message) from None
        except SourceError as exc:
            if exc.status == 409:
                raise
            # A link says what a file would; anything else stays unnamed.
            ours = (NOT_A_CALENDAR, CALENDAR_TOO_BIG, TOO_MANY_REPEATS)
            message = exc.detail if exc.detail in ours else "invalid calendar"
            await self.auth.record_calendar_sync(person_id, message)
            raise SourceError(502, message) from None
        except Exception:  # noqa: BLE001 - no upstream exception text may reach a response or auth store.
            message = FetchError("network").message
            await self.auth.record_calendar_sync(person_id, message)
            raise SourceError(502, message) from None
        await self.auth.record_calendar_sync(person_id, None)
        return result

    async def link_status(self, person_id) -> dict:
        link = await self.auth.calendar_link(person_id)
        return {
            "connected": link is not None,
            "host": link["host"] if link else None,
            "last_synced_at": str(link["last_synced_at"])
            if link and link["last_synced_at"]
            else None,
            "last_error": link["last_error"] if link else None,
        }

    async def disconnect_link(self, person_id):
        await self.auth.remove_calendar_link(person_id)

    async def sync_all(self):
        if self.running():
            return
        for person_id in await self.auth.calendar_link_people():
            if self.running():
                return
            try:
                await self._sync_link(person_id)
            except Exception:  # noqa: BLE001 - one member's failed sync cannot stop another member.
                try:
                    link = await self.auth.calendar_link(person_id)
                    if link and not link["last_error"]:
                        await self.auth.record_calendar_sync(
                            person_id, FetchError("network").message
                        )
                except Exception:  # noqa: BLE001 - record-store failure must not stop the sync pass.
                    log.warning("calendar sync status could not be saved")

    async def add_manual(self, person_id, spec) -> dict:
        async with self.lock:
            self._idle()
            if not isinstance(spec, dict):
                raise SourceError(422, "invalid commitment")
            title = _clean_title(spec)
            visibility = spec.get("visibility", "shared")
            repeat = spec.get("repeat", "none")
            if visibility not in ("shared", "busy_only") or repeat not in (
                "none",
                "weekdays",
                "weekly",
            ):
                raise SourceError(422, "invalid visibility or repeat")
            begin, finish = _local_span(spec)
            start, _ = self._window()
            days = [start.date() + timedelta(days=n) for n in range(7)]
            dates = [
                day
                for day in days
                if day >= begin.date()
                and (
                    (repeat == "none" and day == begin.date())
                    or (repeat == "weekdays" and day.weekday() < 5)
                    or (repeat == "weekly" and day.weekday() == begin.weekday())
                )
            ]
            if not dates:
                raise SourceError(422, "commitment must occur inside the calendar window")
            people = await self.household.read(
                "MATCH (p:Person {id: $id}) RETURN p.can_drive AS can_drive", {"id": person_id}
            )
            if not people:
                raise SourceError(404, "unknown person")
            place_id = spec.get("place_id")
            if place_id is not None and not isinstance(place_id, str):
                raise SourceError(422, "unknown place")
            if place_id is not None:
                places = await self.household.read(
                    "MATCH (l:Location {id: $id}) WHERE l.owner_id IS NULL OR l.owner_id = $person RETURN l.id AS id",
                    {"id": place_id, "person": person_id},
                )
                if not places:
                    raise SourceError(422, "unknown place")
            dependent = spec.get("for_person_id")
            if dependent is not None and not isinstance(dependent, str):
                raise SourceError(422, "choose a dependent")
            if dependent is not None:
                dependents = await self.household.read(
                    "MATCH (p:Person {id: $id, is_dependent: true}) RETURN p.id AS id",
                    {"id": dependent},
                )
                if not dependents:
                    raise SourceError(422, "choose a dependent")
            counts = await self.household.read(
                "MATCH (c:Commitment {owner_id: $person, source: 'manual'}) RETURN count(c) AS n",
                {"person": person_id},
            )
            if counts[0]["n"] + len(dates) > MAX_MANUAL_COMMITMENTS:
                raise SourceError(409, "manual commitment limit reached")
            shown, sealed = (
                conceal(self.keys, person_id, title) if visibility == "busy_only" else (title, None)
            )
            vector = self.embedder.embed([shown])[0]
            uid = "manual-" + uuid4().hex
            rows = [
                {
                    "id": f"{uid}|{day}",
                    "uid": uid,
                    "title": shown,
                    "title_sealed": sealed,
                    "start": datetime.combine(
                        day, begin.time(), self.onboarding.household_zone()
                    ).isoformat(),
                    "end": datetime.combine(
                        day, finish.time(), self.onboarding.household_zone()
                    ).isoformat(),
                    "owner_id": person_id,
                    "visibility": visibility,
                    "embedding": vector,
                }
                for day in dates
            ]
            statements = [
                (
                    (
                        "UNWIND $rows AS row CREATE (c:Commitment {id: row.id, uid: row.uid, title: row.title, "
                        "title_sealed: row.title_sealed, start: datetime(row.start), end: datetime(row.end), "
                        "owner_id: row.owner_id, visibility: row.visibility, source: 'manual', version: 1, kind: 'event'}) "
                        "SET c.emb=vector(row.embedding, 384, FLOAT32) WITH c, row "
                        "MATCH (p:Person {id: row.owner_id}) CREATE (p)-[:ATTENDS]->(c)"
                    ),
                    {"rows": rows},
                )
            ]
            ids = [row["id"] for row in rows]
            if place_id is not None:
                statements.append(
                    (
                        "MATCH (c:Commitment), (l:Location {id: $place}) WHERE c.id IN $ids CREATE (c)-[:AT]->(l)",
                        {"ids": ids, "place": place_id},
                    )
                )
            capability = "driver" if dependent and people[0]["can_drive"] else None
            if dependent is not None:
                statements.append(
                    (
                        "MATCH (c:Commitment), (p:Person {id: $person}) WHERE c.id IN $ids CREATE (c)-[:FOR]->(p)",
                        {"ids": ids, "person": dependent},
                    )
                )
            if capability:
                statements.append(
                    (
                        "MATCH (c:Commitment), (p:Person {id: $person}) WHERE c.id IN $ids CREATE (c)-[:REQUIRES {capability: 'driver'}]->(p)",
                        {"ids": ids, "person": person_id},
                    )
                )
            await self.household.transaction(statements)
            return {
                "commitments": [
                    {
                        "id": row["id"],
                        "title": title,
                        "start": row["start"],
                        "end": row["end"],
                        "place_id": place_id,
                        "for_person_id": dependent,
                        "requires": capability,
                        "visibility": visibility,
                        "source": "manual",
                    }
                    for row in rows
                ]
            }

    async def list_own(self, person_id) -> list[dict]:
        start, end = self._window()
        rows = await self.household.read(
            "MATCH (c:Commitment {owner_id: $person}) "
            "WHERE c.source IN ['ics', 'manual'] AND c.start >= datetime($start) AND c.start < datetime($end) "
            "OPTIONAL MATCH (c)-[:AT]->(l:Location) OPTIONAL MATCH (c)-[:FOR]->(p:Person) "
            "OPTIONAL MATCH (c)-[r:REQUIRES]->(:Person) "
            "RETURN c.id AS id, c.title AS title, c.title_sealed AS title_sealed, c.start AS start, c.end AS end, "
            "c.visibility AS visibility, c.source AS source, l.id AS place_id, p.id AS for_person_id, r.capability AS requires "
            "ORDER BY c.start, c.id LIMIT 200",
            {"person": person_id, "start": start.isoformat(), "end": end.isoformat()},
        )
        for row in rows:
            row["title"] = reveal(self.keys, person_id, row, person_id)
            row.pop("title_sealed", None)
            row["start"], row["end"] = (
                _datetime(row["start"]).isoformat(),
                _datetime(row["end"]).isoformat(),
            )
        return rows

    async def edit_manual(self, person_id, commitment_id, spec) -> dict:
        async with self.lock:
            self._idle()
            if not isinstance(spec, dict):
                raise SourceError(422, "invalid commitment")
            title = _clean_title(spec)
            visibility = spec.get("visibility", "shared")
            if visibility not in ("shared", "busy_only"):
                raise SourceError(422, "invalid visibility")
            begin, finish = _local_span(spec)
            start, _ = self._window()
            if begin.date() not in [start.date() + timedelta(days=n) for n in range(7)]:
                raise SourceError(422, "commitment must occur inside the calendar window")
            rows = await self.household.read(
                "MATCH (c:Commitment {id: $id, owner_id: $person, source: 'manual'}) "
                "OPTIONAL MATCH (c)-[:AT]->(l:Location) OPTIONAL MATCH (c)-[:FOR]->(p:Person) "
                "OPTIONAL MATCH (c)-[r:REQUIRES]->(:Person) "
                "RETURN l.id AS place_id, p.id AS for_person_id, r.capability AS requires",
                {"id": commitment_id, "person": person_id},
            )
            if not rows:
                raise SourceError(404, "unknown commitment")
            shown, sealed = (
                conceal(self.keys, person_id, title) if visibility == "busy_only" else (title, None)
            )
            zone = self.onboarding.household_zone()
            new_start = datetime.combine(begin.date(), begin.time(), zone).isoformat()
            new_end = datetime.combine(finish.date(), finish.time(), zone).isoformat()
            await self.household.transaction(
                [
                    (
                        (
                            "MATCH (c:Commitment {id: $id, owner_id: $person, source: 'manual'}) "
                            "SET c.title = $title, c.title_sealed = $sealed, c.start = datetime($start), "
                            "c.end = datetime($end), c.visibility = $visibility, "
                            "c.emb = vector($embedding, 384, FLOAT32), "
                            "c.version = coalesce(c.version, 0) + 1"
                        ),
                        {
                            "id": commitment_id,
                            "person": person_id,
                            "title": shown,
                            "sealed": sealed,
                            "start": new_start,
                            "end": new_end,
                            "visibility": visibility,
                            "embedding": self.embedder.embed([shown])[0],
                        },
                    )
                ]
            )
            return {
                "id": commitment_id,
                "title": title,
                "start": new_start,
                "end": new_end,
                "place_id": rows[0]["place_id"],
                "for_person_id": rows[0]["for_person_id"],
                "requires": rows[0]["requires"],
                "visibility": visibility,
                "source": "manual",
            }

    async def delete_manual(self, person_id, commitment_id):
        async with self.lock:
            self._idle()
            rows = await self.household.read(
                "MATCH (c:Commitment {id: $id, owner_id: $person, source: 'manual'}) RETURN c.id AS id",
                {"id": commitment_id, "person": person_id},
            )
            if not rows:
                raise SourceError(404, "unknown commitment")
            await self.household.transaction(
                tombstone_statements([commitment_id], datetime.now(UTC))
            )


def _clean_title(spec: dict) -> str:
    title = spec.get("title")
    if (
        not isinstance(title, str)
        or not 1 <= len(title.strip()) <= 80
        or any(unicodedata.category(c).startswith("C") for c in title)
    ):
        raise SourceError(422, "title must be 1 to 80 characters without control characters")
    return title.strip()


def _local_span(spec: dict) -> tuple[datetime, datetime]:
    try:
        begin, finish = (
            datetime.fromisoformat(spec["start"]),
            datetime.fromisoformat(spec["end"]),
        )
        if (
            begin.tzinfo is not None
            or finish.tzinfo is not None
            or finish <= begin
            or finish.date() != begin.date()
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise SourceError(
            422, "use local start and end times on the same day, with end after start"
        ) from None
    return begin, finish


async def calendar_sync_loop(
    sources,
    *,
    sleep=asyncio.sleep,
    interval_s=CALENDAR_SYNC_MINUTES * 60,
    jitter_s=CALENDAR_SYNC_JITTER_S,
):
    while True:
        await sleep(interval_s + random.uniform(0, jitter_s))
        try:
            await sources.sync_all()
        except Exception:  # noqa: BLE001 - the background loop survives arbitrary per-pass failures.
            # Cancellation derives from BaseException and propagates to shutdown.
            log.warning("calendar sync pass failed")
