"""One reading of a message by the model, and the rules in code that keep it safe."""

import asyncio
import json
from datetime import date

import pytest
from backend.app.agents.understand import WHAT_CHANGED, understand
from backend.app.embed.embedder import HashEmbedder
from backend.tests.test_api import running

TODAY = date(2026, 12, 15)
PICKUP, CLINIC, RIDE = "Sophie school pickup", "Clinic appointment", "Drive Ellie to appointment"


class Live:
    """Answers like a live model: picks an event by title from the numbered list it was shown."""

    provider, model = "groq", "stub"

    def __init__(self, message="change", title=None, **change):
        self.message, self.title, self.change = message, title, change
        self.prompts = []

    async def complete_json(self, *, user, schema, system, **_):
        self.prompts.append(user)
        event = self.change.pop("event", None)
        if self.title:
            event = next(
                int(line.split(".")[0]) for line in user.splitlines() if f". {self.title} |" in line
            )
        return schema(message=self.message, event=event, **self.change)


def read(household_store, llm, text, reporter="sarah", setup=None, **kwargs):
    async def scenario():
        household = await household_store()
        try:
            if setup:
                await household.write(setup)
            return await understand(
                household, HashEmbedder(), llm, text, today=TODAY, reporter=reporter, **kwargs
            )
        finally:
            await household.close()

    return asyncio.run(scenario())


def facts(result):
    change = result.match.change
    return (
        result.match.title,
        change.kind,
        result.match.dropped_person,
        f"{change.new_start:%H:%M}" if change.new_start else None,
        f"{change.new_end:%H:%M}" if change.new_end else None,
    )


@pytest.mark.parametrize(
    "text, reporter, title, change, expected",
    [
        (
            "my meeting runs over till half six",
            "sarah",
            "Weekly sync",
            {"change": "extend", "new_end": "18:30"},
            ("Weekly sync", "extend", None, None, "18:30"),
        ),
        (
            "the clinic moved to 4:30",
            "ellie",
            CLINIC,
            {"change": "move", "new_start": "16:30"},
            (CLINIC, "move", None, "16:30", "17:30"),
        ),
        # The dangerous reading: running late must never cancel what others wait on.
        (
            "stuck in traffic, won't reach Ellie in time",
            "william",
            CLINIC,
            {"change": "cover", "still_happens": True},
            (RIDE, "cover", "william", None, None),
        ),
        (
            "I can't take mom to the clinic",
            "william",
            RIDE,
            {"change": "cover", "still_happens": True},
            (RIDE, "cover", "william", None, None),
        ),
        (
            "can someone get Sophie?",
            "sarah",
            PICKUP,
            {"change": "cover", "still_happens": True},
            (PICKUP, "cover", "sarah", None, None),
        ),
        (
            "I can't pick her up",
            "sarah",
            PICKUP,
            {"change": "cover", "still_happens": True},
            (PICKUP, "cover", "sarah", None, None),
        ),
        (
            "Sophie is sick",
            "sarah",
            PICKUP,
            {"change": "cancel", "still_happens": False},
            (PICKUP, "cancel", None, None, None),
        ),
        # Nobody else needs it, or it is the writer's own: not going calls it off.
        (
            "not going to the gym",
            "emma",
            "Gym",
            {"change": "cover", "still_happens": True},
            ("Gym", "cancel", None, None, None),
        ),
        (
            "I won't go to the clinic",
            "ellie",
            CLINIC,
            {"change": "cover", "still_happens": True},
            (CLINIC, "cancel", None, None, None),
        ),
        # A new end with the start unchanged is an extend, earlier too.
        (
            "I need to leave the sync at 4, not 5",
            "sarah",
            "Weekly sync",
            {"change": "move", "new_start": "15:00", "new_end": "16:00"},
            ("Weekly sync", "extend", None, None, "16:00"),
        ),
        # Past midnight, and without am or pm the reading nearest the event.
        (
            "my sync runs till half past midnight",
            "sarah",
            "Weekly sync",
            {"change": "extend", "new_end": "00:30"},
            ("Weekly sync", "extend", None, None, "00:30"),
        ),
        (
            "sync moved to 4",
            "sarah",
            "Weekly sync",
            {"change": "move", "new_start": "04:00"},
            ("Weekly sync", "move", None, "16:00", "18:00"),
        ),
        (
            "I don't need a ride today",
            "ellie",
            RIDE,
            {"change": "cancel", "still_happens": False},
            (RIDE, "cancel", None, None, None),
        ),
        (
            "weekly sync got cancelled, yay",
            "sarah",
            "Weekly sync",
            {"change": "cancel"},
            ("Weekly sync", "cancel", None, None, None),
        ),
    ],
)
def test_the_reading_and_the_rules(household_store, text, reporter, title, change, expected):
    result = read(household_store, Live(title=title, **change), text, reporter)
    assert result.kind == "change", result
    assert facts(result) == expected
    assert result.match.day == TODAY


@pytest.mark.parametrize(
    "title, change",
    [
        (None, {"change": "cancel", "event": 99}),
        (None, {"change": "cancel"}),
        ("Weekly sync", {"change": "extend"}),
        ("Weekly sync", {"change": "move"}),
        ("Weekly sync", {"change": "move", "new_start": "18:00", "new_end": "17:00"}),
        ("Weekly sync", {"change": "extend", "new_end": "14:00"}),
        ("Weekly sync", {"change": "extend", "new_end": "02:00"}),
        ("Weekly sync", {"change": "extend", "new_end": "25:00"}),
        ("Weekly sync", {}),
    ],
)
def test_what_cannot_be_right_is_asked_never_guessed(household_store, title, change):
    result = read(household_store, Live(title=title, **change), "something about my day")
    assert (result.kind, result.match) == ("unclear", None)
    assert result.detail == WHAT_CHANGED if title else result.detail.startswith("Which plan")


def test_a_time_said_with_pm_may_be_far_from_the_old_one(household_store):
    llm = Live(title="Weekly sync", change="move", new_start="05:00")
    assert read(household_store, llm, "sync moved to 5 am").match.change.kind == "move"


@pytest.mark.parametrize(
    "llm, text, kind",
    [
        (Live("question"), "who has pickup?", "question"),
        (Live("other"), "did you eat?", "other"),
        (Live(event=1, change="cancel"), "cancel the sync on 30 Dec", "too_far"),
    ],
)
def test_questions_talk_and_days_too_far(household_store, llm, text, kind):
    assert read(household_store, llm, text).kind == kind


def test_what_the_model_sees(household_store):
    llm = Live("other")
    read(
        household_store,
        llm,
        "hello",
        "william",
        setup="MATCH (c:Commitment {title: 'Gym'}) SET c.visibility = 'busy_only'",
    )
    (prompt,) = llm.prompts
    assert "TODAY: Tue 15 Dec" in prompt
    assert "WRITER: William, dad" in prompt
    assert "- Ellie, William's mother" in prompt and "- Sophie, daughter, a dependent" in prompt
    assert "cares for" in prompt
    assert f"{PICKUP} | Sarah | for Sophie" in prompt
    assert "Gym" not in prompt
    # Private notes live in other stores and never reach this prompt.
    assert "clinic offered" not in prompt.casefold()
    assert prompt.count("\n1. ") == 1 and json.dumps("hello") in prompt


def test_a_picked_plan_is_the_only_one_shown(household_store):
    llm = Live(change="extend", new_end="18:30")

    async def scenario():
        household = await household_store()
        try:
            (row,) = await household.read(
                "MATCH (c:Commitment {title: 'Weekly sync'}) RETURN c.id AS id"
            )
            return await understand(
                household,
                HashEmbedder(),
                llm,
                "till 6:30",
                today=TODAY,
                reporter="sarah",
                about=row["id"],
            )
        finally:
            await household.close()

    assert asyncio.run(scenario()).match.title == "Weekly sync"
    assert "2. " not in llm.prompts[0]


class Watched:
    """The practice model for the helpers, a live reading for the message."""

    provider, model = "groq", "stub"

    def __init__(self, inner, reading):
        self.inner, self.reading, self.purposes = inner, reading, []

    async def complete_json(self, **kwargs):
        self.purposes.append(kwargs["purpose"])
        if kwargs["purpose"] == "understand":
            return await self.reading.complete_json(**kwargs)
        return await self.inner.complete_json(**kwargs)


@pytest.mark.parametrize(
    "text, extra",
    [("@wegotchu my sync is running over till half six", {}), ("till 18:30 for the sync", {})],
)
def test_one_change_message_costs_one_call_before_the_helpers(tmp_path, monkeypatch, text, extra):
    from backend.app.api import routes

    reading = Live(title="Weekly sync", change="extend", new_end="18:30")
    seen = []
    real = routes.get_llm

    def watched(settings, log):
        llm = Watched(real(settings, log), reading)
        seen.append(llm)
        return llm

    monkeypatch.setattr(routes, "get_llm", watched)

    async def scenario():
        async with running(tmp_path) as (_app, client):
            body = {"text": text, "find_fix": "@" not in text, **extra}
            reply = (await client.post("/chat", json=body)).json()
            assert reply["kind"] == "change", reply
            await client.get(f"/runs/{reply['run_id']}/stream")
            run = (await client.get(f"/runs/{reply['run_id']}")).json()
            assert run["plans"], run

    asyncio.run(scenario())
    purposes = [p for llm in seen for p in llm.purposes]
    assert purposes[0] == "understand" and purposes.count("understand") == 1
    assert not {"chat_sort", "parse_disruption"} & set(purposes)


def test_the_route_offers_the_choices_when_the_model_cannot_tell(tmp_path, monkeypatch):
    from backend.app.api import routes

    reading = Live(event=None, change="cancel")
    real = routes.get_llm
    monkeypatch.setattr(routes, "get_llm", lambda s, log: Watched(real(s, log), reading))

    async def scenario():
        async with running(tmp_path) as (app, client):
            reply = (
                await client.post("/chat", json={"text": "that one is off", "find_fix": True})
            ).json()
            assert reply["kind"] == "answer" and reply["choices"], reply
            assert not app.state.wegotchu.runs

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "change",
    [
        {"change": "cancel", "still_happens": True},
        {"change": "cancel", "still_happens": None},
        {"change": "cover", "still_happens": False},
        {"change": "cover"},
    ],
)
def test_answers_that_do_not_fit_are_asked_back(household_store, change):
    result = read(household_store, Live(title=PICKUP, **change), "about the pickup", "sarah")
    assert result.detail == f"Is {PICKUP} cancelled, or does someone else need to do it?"
    assert [(c["title"], c["change"]) for c in result.choices] == [
        ("It\u2019s cancelled", "cancel"),
        ("Someone else needs to do it", "cover"),
    ]


def test_a_carer_who_is_ill_leaves_their_event_needing_someone(household_store):
    # A block of hours for somebody else: the model says it still happens, so it is kept.
    llm = Live(title=PICKUP, change="cover", still_happens=True)
    result = read(household_store, llm, "I have a fever and cannot come", "sarah")
    assert result.match.change.kind == "cover"


@pytest.mark.parametrize("change, still", [("cover", None), ("cancel", True), ("cancel", False)])
@pytest.mark.parametrize(
    "text, reporter, title, covers",
    [
        # Whoever does it says they cannot: the words decide, also when the model hesitates.
        ("I can't take mom to the clinic today", "william", RIDE, True),
        ("ugh. cant do the pickup, sorry", "sarah", PICKUP, True),
        ("the car is dead so I won't be able to do it", "william", RIDE, True),
        ("my car won't start, cant take her", "william", RIDE, True),
        # The words also name a reason it may be off, or someone else who cannot: ask.
        ("train cancelled, I can't make it to the pickup", "sarah", PICKUP, False),
        ("I have a fever and can't come", "sarah", PICKUP, False),
        ("she can't go", "william", RIDE, False),
        ("mum is so tired, can't go", "william", RIDE, False),
        ("I can't believe this drive", "william", RIDE, False),
        ("I can't, she doesn't need it any more", "william", RIDE, False),
        # Not the one who does it.
        ("I can't see how that works", "emma", PICKUP, False),
    ],
)
def test_i_cannot_do_it_needs_someone_else(
    household_store, text, reporter, title, covers, change, still
):
    llm = Live(title=title, change=change, still_happens=still)
    result = read(household_store, llm, text, reporter)
    if covers:
        assert facts(result)[:3] == (title, "cover", reporter)
    else:
        assert result.kind == "unclear" and [c["change"] for c in result.choices] == [
            "cancel",
            "cover",
        ]


@pytest.mark.parametrize(
    "text, reporter, kind",
    [
        ("Can someone get Sophie? I'm not going to make it", "sarah", "change"),
        ("Can someone tell me when the pickup is?", "sarah", "question"),
        ("I can't remember when the pickup is?", "sarah", "question"),
        # Not the one who does it: only asking.
        ("Can someone get Sophie?", "emma", "question"),
    ],
)
def test_asking_for_someone_hands_over_the_writers_own_job(household_store, text, reporter, kind):
    result = read(household_store, Live("question", title=PICKUP), text, reporter)
    assert result.kind == kind
    if kind == "change":
        assert facts(result)[:3] == (PICKUP, "cover", "sarah")


def test_i_cannot_get_them_there_is_about_the_writers_own_drive(household_store):
    llm = Live(title=CLINIC, change="cover", still_happens=True)
    # The appointment itself names no driver; only the drive that belongs to it does.
    setup = f"MATCH (:Commitment {{title: '{CLINIC}'}})-[r:REQUIRES|FOR]->() DELETE r"
    text = "I can't get Ellie to the clinic"
    result = read(household_store, llm, text, "william", setup=setup)
    assert facts(result)[:3] == (RIDE, "cover", "william")


def test_a_carer_who_cannot_come_never_calls_off_the_care(household_store):
    # A nanny's hours: nobody is named on the event, and it is the carer's own.
    setup = (
        "MATCH (p:Person {id: 'emma'}) MATCH (p)-[:ATTENDS]->(c:Commitment {title: 'Gym'}) "
        "SET c.title = 'Emma with the kids' CREATE (c)-[:REQUIRES {capability: 'supervisor'}]->(p)"
    )
    llm = Live(title="Emma with the kids", change="cover", still_happens=True)
    result = read(household_store, llm, "I have to be at the hospital", "emma", setup=setup)
    assert facts(result)[:3] == ("Emma with the kids", "cover", "emma")


def test_the_person_it_is_for_calls_it_off_by_not_going(household_store):
    # Ellie is the patient; that somebody has to drive does not make her the one who does it.
    setup = (
        "MATCH (p:Person {id: 'ellie'}), (c:Commitment {title: 'Clinic appointment'}) "
        "CREATE (c)-[:REQUIRES {capability: 'driver'}]->(p)"
    )
    llm = Live(title=CLINIC, change="cancel", still_happens=False)
    result = read(household_store, llm, "Can't make the clinic today", "ellie", setup=setup)
    assert facts(result)[:2] == (CLINIC, "cancel")


def test_a_later_day_is_too_far(household_store):
    assert read(household_store, Live("later_date"), "the 4th of January").kind == "too_far"


def test_a_second_change_is_flagged(household_store):
    llm = Live(title="Weekly sync", change="extend", new_end="18:00", more=True)
    assert read(household_store, llm, "sync till 6 and the pickup is off").more is True


@pytest.mark.parametrize("path", ["/chat", "/runs"])
@pytest.mark.parametrize("change, kind", [("cancel", "cancel"), ("cover", "cover")])
def test_the_senders_own_answer_needs_no_model(tmp_path, monkeypatch, path, change, kind):
    from backend.app.api import routes

    reading = Live("other")
    real = routes.get_llm
    monkeypatch.setattr(routes, "get_llm", lambda s, log: Watched(real(s, log), reading))

    async def scenario():
        async with running(tmp_path) as (app, client):
            (row,) = await app.state.wegotchu.household.read(
                "MATCH (c:Commitment {title: $t}) RETURN c.id AS id", {"t": PICKUP}
            )
            body = {"text": "about the pickup", "about": row["id"], "change": change}
            reply = (await client.post(path, json=body)).json()
            await client.get(f"/runs/{reply['run_id']}/stream")
            (hit,) = await app.state.wegotchu.household.read(
                "MATCH (:Run {id: $id})-[:TRIGGERED_BY]->(:Disruption)-[a:AFFECTS]->() "
                "RETURN a.kind AS kind",
                {"id": reply["run_id"]},
            )
            assert hit["kind"] == {"cancel": "drop"}.get(kind, kind)
            assert (
                await client.post(path, json={"text": "x", "change": change})
            ).status_code == 422

    asyncio.run(scenario())
    assert not reading.prompts


OFF = {"change": "cancel", "still_happens": False}


@pytest.mark.parametrize(
    "text, reporter, title, passes",
    [
        ("my car is making a horrible noise", "william", RIDE, False),
        ("the ride is cancled", "william", RIDE, True),
        ("they caled off the appointment run", "william", RIDE, True),
        ("her cancer scan, what a morning", "william", RIDE, False),
        ("I said yes to opening at the cinema", "william", PICKUP, False),
        ("I have a fever", "william", RIDE, False),
        ("I have a fever", "sarah", PICKUP, False),
        ("she refuses to go. I give up", "sarah", PICKUP, True),
        ("no pick up today", "sarah", PICKUP, True),
        ("no pickup from me today", "sarah", PICKUP, False),
        ("they binned it", "sarah", PICKUP, True),
        ("Sophie has a fever", "sarah", PICKUP, True),
        ("not for me today", "emma", "Gym", True),
    ],
)
def test_what_somebody_needs_is_only_called_off_in_words(
    household_store, text, reporter, title, passes
):
    result = read(household_store, Live(title=title, **OFF), text, reporter)
    if passes:
        assert result.match.change.kind == "cancel", result
    else:
        assert result.kind == "unclear" and [c["change"] for c in result.choices] == [
            "cancel",
            "cover",
        ]
