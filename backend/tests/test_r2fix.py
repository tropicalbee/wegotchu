"""Faults found by using the app like a family (board row R2-FIXBACK)."""

import asyncio
import json
from datetime import date, timedelta

import pytest
from backend.app.api import routes
from backend.app.api.deps import RunRecord
from backend.app.auth.tokens import InvalidInvite
from backend.app.ingest.ics import expand_calendar
from backend.app.llm.mock import _person_reply
from backend.app.planning.reminders import send_due_reminders
from backend.tests.test_api import running, use_member
from backend.tests.test_decisions import Who, close_of, decide, new_plan
from backend.tests.test_e2e import approve_all, run_to_done

DEAD_LINK = "This link doesn’t work any more. Ask for a new one."
CHANGED = "Something in the calendars changed since this plan was made. Ask wegotchu again."
BUSY = "wegotchu is working on a fix. Try again in a minute."
PICKUP = "sophie-pickup@wegotchu|2026-12-15"


def scenario(fn):
    def run(tmp_path, monkeypatch):
        extra = [monkeypatch] if fn.__code__.co_argcount == 4 else []

        async def body():
            async with running(tmp_path) as (app, client):
                await fn(app, client, app.state.wegotchu, *extra)

        asyncio.run(body())

    run.__name__ = fn.__name__
    return run


async def bump(household, plan_id):
    """An edit to one commitment the plan changes."""
    await household.write(
        "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(ch:Change) WITH ch ORDER BY ch.id LIMIT 1 "
        "MATCH (c:Commitment {id: ch.commitment_id}) SET c.version = c.version + 1",
        {"id": plan_id},
    )


async def summary_of(client, run_id):
    items = (await client.get("/thread")).json()["items"]
    return next(i for i in items if i.get("run_id") == run_id)


async def inbox(client):
    return (await client.get("/me/inbox")).json()["items"]


@scenario
async def test_1_signing_out_everywhere_and_newer_links_end_old_links(app, client, state):
    other = await state.auth.create_invite("william")
    old = await state.auth.create_invite("sarah")
    newer, _ = await state.auth.create_device_link("sarah")
    with pytest.raises(InvalidInvite):
        await state.auth.join(old)
    await state.auth.revoke_tokens("sarah")
    client.headers.pop("Authorization")
    for code in (newer, old, "wgi_unknown"):
        reply = await client.post("/auth/join", json={"code": code})
        assert reply.status_code == 401 and reply.json()["detail"] == DEAD_LINK
    assert (await state.auth.join(other))[0].person_id == "william"


@scenario
async def test_2_a_plan_that_no_longer_fits_is_outdated(app, client, state):
    _run, plan_id, affected = await new_plan(client)
    who = Who(app, client)
    person = affected[0]
    await who(person)
    card = (await client.get(f"/plans/{plan_id}/card")).json()
    assert card["outdated"] is False
    assert any(i["kind"] == "approval_requested" for i in await inbox(client))
    await bump(state.household, plan_id)
    card = (await client.get(f"/plans/{plan_id}/card")).json()
    assert card["outdated"] is True
    assert not card["can_approve"] and not card["ready_to_apply"]
    assert await inbox(client) == []
    for reply in (
        await decide(client, plan_id, person),
        await client.post(f"/plans/{plan_id}/apply"),
    ):
        assert reply.status_code == 409 and reply.json()["detail"] == CHANGED
    due = await close_of(state.household, plan_id) - timedelta(minutes=30)
    assert await send_due_reminders(state.household, state.notifier, due) == 0


@scenario
async def test_2b_a_newer_run_supersedes_the_open_plan(app, client, state):
    first_run, first, _ = await new_plan(client)
    _second_run, second, _ = await new_plan(client)
    old = (await client.get(f"/plans/{first}/card")).json()
    new = (await client.get(f"/plans/{second}/card")).json()
    assert old["state"] == "superseded" and new["state"] == "open"
    assert (await summary_of(client, first_run))["summary"] == (
        "The calendars changed, so this plan no longer fits."
    )


@scenario
async def test_3_errors_are_sentences_people_can_read(app, client, state):
    _run, plan_id, affected = await new_plan(client)
    await use_member(app, client, affected[0])
    early = await client.post(f"/plans/{plan_id}/apply")
    assert early.json()["detail"] == "Someone still has to say yes."
    assert (await client.post(f"/plans/{plan_id}/cancel")).status_code == 200
    late = await decide(client, plan_id, affected[0])
    assert late.status_code == 409 and late.json()["detail"] == "This plan was cancelled."
    state.runs["busy"] = RunRecord(run_id="busy")
    busy = await client.post("/runs", json={"text": "Sarah's weekly sync is running till 18:30"})
    assert busy.status_code == 409 and busy.json()["detail"] == BUSY


@scenario
async def test_4_the_thread_and_inbox_follow_the_plan(app, client, state):
    run_id, plan_id, affected = await new_plan(client)
    title = (await summary_of(client, run_id))["summary"]
    assert title.startswith("We've got ") and "fix that works" in title
    await use_member(app, client, affected[0])
    await client.post(f"/plans/{plan_id}/cancel")
    item = await summary_of(client, run_id)
    assert item["summary"].startswith("That plan was cancelled. ")
    assert item["summary"].endswith(" still needs someone.") and item["practice"] is False
    note = next(i for i in await inbox(client) if i["kind"] == "plan_cancelled")
    assert note["plan_id"] == plan_id and note["person_id"] == affected[0]
    assert note["event"] == "Sophie school pickup"
    await state.household.write(
        "MATCH (c:Commitment {title: 'Sophie school pickup'}) SET c.title = 'Busy'"
    )
    hidden = next(i for i in await inbox(client) if i["kind"] == "plan_cancelled")
    assert hidden["event"] is None
    failed, _ = await run_to_done(client, "Sarah's weekly sync is a bit odd")
    assert (await summary_of(client, failed))["summary"] == (
        "We couldn't finish this one. Name the plan and the new time, or try again in a minute."
    )
    state.settings.start_empty = True  # a real family still on the practice model
    item = await summary_of(client, failed)
    assert item["practice"] is True and "practice mode" in item["summary"]


@scenario
async def test_5_why_not_is_plain_words_and_keeps_private_titles(app, client, state):
    run_id, _ = await run_to_done(client)
    emma = (await client.get(f"/runs/{run_id}/why/emma")).json()["path_text"]
    assert emma == "Emma has stepped in a lot lately, so we asked someone else."
    await state.household.write(
        "MATCH (c:Commitment) WHERE c.owner_id = 'william' SET c.visibility = 'busy_only'"
    )
    text = (await client.get(f"/runs/{run_id}/why/william")).json()["path_text"]
    for word in ("double_booking", "scored", "rejected", "unattended_dependent", "Drive Ellie"):
        assert word not in text
    chat = (await client.post("/chat", json={"text": "why not William?"})).json()
    assert chat["text"] == text and "Drive Ellie" not in json.dumps(chat)
    await approve_all(app, client, run_id)
    plan_id = (await client.get(f"/runs/{run_id}")).json()["plans"][0]["plan_id"]
    assert (await client.post(f"/plans/{plan_id}/apply")).status_code == 200
    did = (await client.get(f"/runs/{run_id}/why/william")).json()["path_text"]
    assert did == "William did take Sophie school pickup."


@scenario
async def test_6_which_plan_changed_offers_choices_and_takes_an_answer(app, client, state):
    await use_member(app, client, "william")
    await state.household.write(
        "MATCH (c:Commitment {owner_id: 'emma'}) SET c.visibility = 'busy_only'"
    )
    text = "something about the pickup today"
    reply = (await client.post("/chat", json={"text": text, "find_fix": True})).json()
    ids = [c["id"] for c in reply["choices"]]
    assert PICKUP in ids and len(ids) <= 5
    assert all(set(c) == {"id", "title", "when"} and c["title"] != "Busy" for c in reply["choices"])
    hidden = await state.household.read(
        "MATCH (c:Commitment {owner_id: 'emma'}) RETURN c.id AS id LIMIT 1"
    )
    for about in (hidden[0]["id"], "nope"):
        for path in ("/chat", "/runs"):
            bad = await client.post(path, json={"text": text, "about": about})
            assert bad.status_code == 422, (path, about, bad.text)
    no_change = await client.post("/chat", json={"text": text, "about": PICKUP, "find_fix": True})
    assert no_change.json()["kind"] == "answer"
    assert no_change.json()["text"] == "What changed? Tell us the new time, or say it’s cancelled."
    assert not state.runs
    started = await client.post(
        "/chat", json={"text": "that one is cancelled", "about": PICKUP, "find_fix": True}
    )
    assert started.json()["kind"] == "change", started.text
    run_id = started.json()["run_id"]
    await client.get(f"/runs/{run_id}/stream")
    run = (await client.get(f"/runs/{run_id}")).json()
    assert run["disruption"]["commitment_id"] == PICKUP


@scenario
async def test_7_called_but_not_understood_gets_an_offer(app, client, state):
    reply = (await client.post("/chat", json={"text": "@wegotchu stuck at work"})).json()
    assert reply["kind"] == "message" and reply["offer"] is True


@scenario
async def test_8_sending_the_same_message_twice_does_it_once(app, client, state):
    body = {"text": "see you all tonight", "client_id": "abcd1234-x"}
    first, second = await asyncio.gather(
        client.post("/chat", json=body), client.post("/chat", json=body)
    )
    third = await client.post("/chat", json=body)
    assert first.json() == second.json() == third.json()
    stored = await state.household.read("MATCH (m:ChatMessage) RETURN count(m) AS n")
    assert stored[0]["n"] == 1
    bad = await client.post("/chat", json={"text": "hi", "client_id": "no spaces here!"})
    assert bad.status_code == 422


def test_9_cancelled_events_are_skipped():
    events = "".join(
        f"BEGIN:VEVENT\r\nUID:{uid}\r\nDTSTART:20261215T100000Z\r\nDTEND:20261215T110000Z\r\n"
        f"SUMMARY:{uid}\r\n{extra}END:VEVENT\r\n"
        for uid, extra in (("kept", ""), ("gone", "STATUS:CANCELLED\r\n"))
    )
    data = f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//EN\r\n{events}END:VCALENDAR\r\n"
    records = expand_calendar(data.encode(), "sarah", date(2026, 12, 15))
    assert [r.title for r in records] == ["kept"]


@scenario
async def test_9b_the_nameless_place_is_never_shown(app, client, state):
    await state.household.write("CREATE (:Location {id: 'import-none', name: ''})")
    await state.household.write(
        "MATCH (c:Commitment {id: $id}), (l:Location {id: 'import-none'}) CREATE (c)-[:AT]->(l)",
        {"id": PICKUP},
    )
    await use_member(app, client, "sarah")
    places = (await client.get("/household/places")).json()["places"]
    assert places and "import-none" not in [p["id"] for p in places]
    missing = (await client.get("/household/checklist")).json()["places_without_travel"]
    assert "import-none" not in [p["id"] for p in missing]
    graph = (await client.get("/household/graph")).json()
    assert "import-none" not in json.dumps(graph)


@scenario
async def test_10_checklist_people_carry_role_and_driving(app, client, state):
    people = (await client.get("/household/checklist")).json()["people"]
    assert all(isinstance(p["can_drive"], bool) and "role" in p for p in people)
    assert any(p["role"] for p in people)


@scenario
async def test_11_import_and_length_errors_are_sentences(app, client, state):
    async def upload(data):
        reply = await client.post(
            "/household/import-ics",
            data={"person_id": "sarah"},
            files={"file": ("a.ics", data, "text/calendar")},
        )
        return reply.status_code, reply.json()["detail"]

    assert await upload(b"nope") == (
        422,
        "That file isn’t a calendar. Export it as .ics and try again.",
    )
    too_big = "That calendar is too big. The limit is 1 MB."
    assert await upload(b"x" * (1_000_000 + 100_000)) == (413, too_big)
    assert await upload(b"x" * 3_000_000) == (413, too_big)
    long_name = await client.post("/household/places", json={"name": "n" * 200})
    assert long_name.status_code == 422
    assert long_name.json()["detail"] == "That name is too long. Keep it to 60 characters."


def test_12_the_practice_reply_sounds_like_a_person():
    sections = {
        "request": {"commitment_id": "c"},
        "commitments": [{"id": "c", "uid": "u"}],
        "constraints": [{"commitment_uid": "u", "flexibility": "droppable"}],
    }
    user = "".join(f"## {name}\n{json.dumps(value)}\n" for name, value in sections.items())
    assert _person_reply(user)["public_text"] == "I can make it work."


class SilentLLM:
    """A provider that accepts the request and never answers."""

    provider, model = "groq", "silent"

    def __init__(self, sorted_as=None):
        self.sorted_as = sorted_as

    async def complete_json(self, *, purpose, schema, **_kwargs):
        if purpose == "chat_sort" and self.sorted_as:
            return schema(kind=self.sorted_as)
        await asyncio.sleep(60)


@scenario
async def test_13_an_ai_that_never_answers_is_given_up_on(app, client, state, monkeypatch):
    state.settings.llm_interactive_timeout_s = 0.2
    for sorted_as, body in (
        (None, {"text": "@wegotchu stuck at work"}),
        ("question", {"text": "@wegotchu can you help?"}),
        (None, {"text": "that one is cancelled", "about": PICKUP, "find_fix": True}),
    ):
        monkeypatch.setattr(routes, "get_llm", lambda *_a, s=sorted_as: SilentLLM(s))
        reply = await asyncio.wait_for(client.post("/chat", json=body), 5)
        assert reply.status_code == 502, reply.text
        assert reply.json()["detail"] == (
            "The AI isn’t answering right now. Try again in a minute."
        )
    stored = await state.household.read("MATCH (m:ChatMessage) RETURN count(m) AS n")
    assert stored[0]["n"] == 0 and not state.runs


@scenario
async def test_14_too_many_repeats_has_its_own_sentence(app, client, state, monkeypatch):
    data = (
        b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//EN\r\nBEGIN:VEVENT\r\nUID:x\r\n"
        b"DTSTART:20261215T100000Z\r\nDURATION:PT1M\r\nRRULE:FREQ=SECONDLY\r\nSUMMARY:s\r\n"
        b"END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    sentence = "That calendar has too many repeating events for us to read."
    upload = await client.post(
        "/household/import-ics",
        data={"person_id": "sarah"},
        files={"file": ("a.ics", data, "text/calendar")},
    )
    assert (upload.status_code, upload.json()["detail"]) == (422, sentence)

    served = [
        data.replace(b"RRULE:FREQ=SECONDLY\r\n", b""),
        data,
    ]

    async def fetch(_url):
        return served.pop(0)

    monkeypatch.setattr(state.sources, "fetch", fetch)
    link = await client.put("/me/calendar-link", json={"url": "https://example.com/a.ics"})
    assert link.status_code == 200, link.text
    again = await client.post("/me/calendar-link/sync")
    assert (again.status_code, again.json()["detail"]) == (502, sentence), again.text


@scenario
async def test_15_the_childs_safety_check_asks_no_model(app, client, state, monkeypatch):
    real = routes.get_llm
    asked = []

    class Watched:
        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            return getattr(self.inner, name)

        async def complete_json(self, **kwargs):
            asked.append(kwargs["agent"])
            return await self.inner.complete_json(**kwargs)

    monkeypatch.setattr(routes, "get_llm", lambda settings, log: Watched(real(settings, log)))
    run_id, _ = await run_to_done(client)
    replies = await state.household.read(
        "MATCH (:Run {id: $id})-[:HAS_MESSAGE]->(m:Message {from_agent: 'advocate:sophie'}) "
        "RETURN m.kind AS kind, m.public_text AS text",
        {"id": run_id},
    )
    assert ("accept", "That works for Sophie.") in {(r["kind"], r["text"]) for r in replies}
    assert asked and not [agent for agent in asked if agent.startswith("advocate")]


@scenario
async def test_16_a_change_that_breaks_nothing_is_good_news(app, client, state):
    state.settings.start_empty = True  # no fix is needed, so practice mode does not matter
    run_id, _ = await run_to_done(client, "Emma's gym is cancelled today")
    item = await summary_of(client, run_id)
    assert item["summary"] == (
        "Good news: nothing else breaks. Change Gym in your calendar and you’re done."
    )
    assert item["clear"] is True and item["practice"] is False and item["plan_ids"] == []
    called = await state.household.read(
        "MATCH (:Run {id: $id})-[c:CALLED]->() RETURN c.tool AS tool ORDER BY c.step",
        {"id": run_id},
    )
    assert [row["tool"] for row in called] == ["match_disruption", "find_cascade"]
    await state.household.write("MATCH (c:Commitment {title: 'Gym'}) SET c.title = 'Busy'")
    assert "Change it in your calendar" in (await summary_of(client, run_id))["summary"]
    broken, _ = await run_to_done(client)
    assert (await summary_of(client, broken))["clear"] is False
