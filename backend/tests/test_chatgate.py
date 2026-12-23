"""Family chat stays free and private: only a sign of a change or a plan question costs AI."""

import asyncio

import pytest
from backend.app.api import routes
from backend.app.llm.client import MissingApiKey
from backend.tests.test_access import DISRUPTION, fake_live_provider, usage
from backend.tests.test_api import running, use_member

WORDS = {"piano", "pickup", "sync", "gym"}  # plan_words leaves people's names out

SENTENCES = [
    ("ok lol", "chat"),
    ("love you all", "chat"),
    ("did you eat?", "chat"),
    ("On my way!", "chat"),
    ("good morning everyone", "chat"),
    ("happy birthday grandma", "chat"),
    ("I'm translate", "chat"),
    ("the pillow is soft", "chat"),
    ("see you at dinner", "chat"),
    ("llego tarde", "chat"),
    ("नमस्ते", "chat"),
    ("I'll bring snacks", "chat"),
    ("haha running gag", "offer"),
    ("Thanks William!", "chat"),
    ("can someone pick up Sophie?", "offer"),
    ("Sophie has a fever", "offer"),
    ("I am ill", "offer"),
    ("No piano today", "offer"),
    ("wegotchu, can you help?", "called"),
    ("@wegotchu I am running late, till 18:30", "called"),
    ("hey @WeGotchu", "called"),
    ("why not William, wegotchu?", "called"),
    ("wegotchus are cute", "chat"),
    ("I can’t make it", "offer"),
    ("I can't make it", "offer"),
    ("we won’t make dinner", "offer"),
    ("stuck in traffic", "offer"),
    ("meeting got postponed", "offer"),
    ("dinner moved to Friday", "offer"),
    ("see you at 6:30", "offer"),
    ("grandpa is in hospital", "offer"),
    ("you take the dog instead", "offer"),
    ("why not William?", "answer"),
    ("who is picking up Sophie", "answer"),
    ("Who has pickup?", "answer"),
    ("What’s my day?", "answer"),
    ("what is my schedule", "answer"),
    ("who covered most?", "answer"),
    ("is this fair?", "answer"),
    ("Is it fair?", "answer"),
    ("show my schedule", "answer"),
    ("who has covered the most?", "answer"),
    ("why didn’t William take Sophie?", "answer"),
    ("who is doing the sync?", "answer"),
    ("who is taking the pickup?", "answer"),
    ("who takes sugar?", "chat"),
    # Remarks that only look like a question are never held back from the family.
    ("Thanks, you made my day", "chat"),
    ("Fair enough", "chat"),
    ("the school fair is Saturday", "chat"),
    ("fairy costume for Sophie", "chat"),
    ("Who has Sophie’s jacket?", "chat"),
    ("Why didn’t Emma call me back?", "chat"),
    ("who has the charger?", "chat"),
    ("why not join us for dinner?", "chat"),
    ("it was my day off", "chat"),
    ("who has pickup? I can’t", "offer"),
]


@pytest.mark.parametrize("text, expected", SENTENCES)
def test_route_of_family_sentences(text, expected):
    from backend.app.agents.chat import chat_route

    assert chat_route(text, WORDS) == expected


def test_a_plan_word_is_what_sends_no_piano_today_to_the_sorter():
    from backend.app.agents.chat import chat_route

    assert chat_route("No piano today", set()) == "chat"


class Untouchable:
    provider = "groq"
    model = "untouchable"

    async def complete_json(self, **_kwargs):
        raise AssertionError("the AI must not be called")


def _untouchable(monkeypatch):
    monkeypatch.setattr(routes, "get_llm", lambda settings, log: Untouchable())


def _no_key(monkeypatch):
    def missing(settings, log):
        raise MissingApiKey("no key set")

    monkeypatch.setattr(routes, "get_llm", missing)


@pytest.mark.parametrize("provider", [_untouchable, _no_key])
def test_chat_is_posted_and_graph_answers_need_no_ai(tmp_path, monkeypatch, provider):
    provider(monkeypatch)

    async def scenario():
        async with running(tmp_path) as (_app, client):
            for text in ("ok lol", "did you eat?", "नमस्ते"):
                reply = await client.post("/chat", json={"text": text})
                assert reply.status_code == 200, reply.text
                assert reply.json()["kind"] == "message"
                assert reply.json()["message"]["text"] == text
            for text in ("Who has pickup?", "What's my day?", "who covered most?"):
                reply = await client.post("/chat", json={"text": text})
                assert reply.status_code == 200, reply.text
                assert reply.json()["kind"] == "answer" and reply.json()["rows"]
                assert "found" not in reply.json()

    asyncio.run(scenario())


def test_chat_works_and_spends_nothing_with_the_daily_allowance_gone(tmp_path, monkeypatch):
    fake_live_provider(monkeypatch)

    async def scenario():
        async with running(tmp_path, llm_daily_calls=3) as (_app, client):
            started = await client.post("/runs", json={"text": DISRUPTION})
            await client.get(f"/runs/{started.json()['run_id']}/stream")
            assert (await usage(client))["used"] == 3
            chat = await client.post("/chat", json={"text": "ok lol"})
            assert chat.status_code == 200 and chat.json()["kind"] == "message", chat.text
            answer = await client.post("/chat", json={"text": "Who has pickup?"})
            assert answer.status_code == 200 and answer.json()["kind"] == "answer", answer.text
            assert (await usage(client))["used"] == 3

    asyncio.run(scenario())


def test_unanswerable_question_goes_to_the_family_unless_it_names_wegotchu(tmp_path, monkeypatch):
    _untouchable(monkeypatch)

    async def scenario():
        async with running(tmp_path) as (app, client):
            for text in ("who has the charger?", "why not join us for dinner?"):
                reply = (await client.post("/chat", json={"text": text})).json()
                assert reply["kind"] == "message" and reply["message"]["text"] == text, reply
                assert "offer" not in reply
            private = (
                await client.post("/chat", json={"text": "@wegotchu, who has the charger?"})
            ).json()
            assert private["kind"] == "answer" and private["text"]
            assert await _stored(app) == ["who has the charger?", "why not join us for dinner?"]

    asyncio.run(scenario())


async def _stored(app):
    rows = await app.state.wegotchu.household.read("MATCH (m:ChatMessage) RETURN m.text AS text")
    return sorted(r["text"] for r in rows)


async def _runs(app):
    return await app.state.wegotchu.household.read(
        "MATCH (r:Run {mode: 'graph'}) RETURN r.id AS id"
    )


def test_a_called_question_stays_private_and_a_called_remark_is_posted_as_written(
    tmp_path, monkeypatch
):
    seen = []

    async def observe(text, llm):
        seen.append(text)
        return "question" if "help" in text else "other"

    monkeypatch.setattr(routes, "sort_message", observe)

    async def scenario():
        async with running(tmp_path) as (app, client):
            asked = (await client.post("/chat", json={"text": "@wegotchu can you help?"})).json()
            assert asked["kind"] == "answer", asked
            remark = (await client.post("/chat", json={"text": "@WeGotchu you are sweet"})).json()
            assert remark["kind"] == "message" and remark["offer"] is True, remark
            assert remark["message"]["text"] == "@WeGotchu you are sweet"
            # The name is taken out before the sorter reads the message.
            assert seen == ["can you help?", "you are sweet"]
            assert await _stored(app) == ["@WeGotchu you are sweet"]

    asyncio.run(scenario())


def test_an_offer_is_posted_for_free_and_only_the_sender_hears_of_it(tmp_path, monkeypatch):
    _untouchable(monkeypatch)

    async def scenario():
        async with running(tmp_path) as (app, client):
            text = "My weekly sync is running late till 18:30"
            async with app.state.wegotchu.notifier.subscribe("ellie") as events:
                reply = (await client.post("/chat", json={"text": text})).json()
                assert reply["kind"] == "message" and reply["offer"] is True, reply
                assert await anext(events) == {
                    "kind": "message_posted",
                    "run_id": None,
                    "plan_id": None,
                }
            assert await _runs(app) == [] and app.state.wegotchu.runs == {}
            await use_member(app, client, "ellie")
            thread = (await client.get("/thread")).json()
            assert thread["items"] == [{"kind": "message", **reply["message"]}]

    asyncio.run(scenario())


def test_find_fix_starts_one_run_without_sorting_or_posting_again(tmp_path, monkeypatch):
    async def never(text, llm):
        raise AssertionError("find_fix must not sort")

    monkeypatch.setattr(routes, "sort_message", never)

    async def scenario():
        async with running(tmp_path) as (app, client):
            text = "My weekly sync is running late till 18:30"
            posted = (await client.post("/chat", json={"text": text})).json()
            fix = await client.post("/chat", json={"text": text, "find_fix": True})
            assert fix.status_code == 200 and fix.json()["kind"] == "change", fix.text
            await client.get(f"/runs/{fix.json()['run_id']}/stream")
            assert len(await _runs(app)) == 1
            assert await _stored(app) == [text]
            thread = (await client.get("/thread")).json()["items"]
            assert [(i["kind"], i["text"]) for i in thread] == [("message", text), ("run", text)]
            assert posted["message"]["ts"] < thread[1]["ts"]

    asyncio.run(scenario())


def test_find_fix_still_asks_which_plan_changed(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            text = "My meeting is running till 18:30"
            reply = await client.post("/chat", json={"text": text, "find_fix": True})
            assert reply.status_code == 200 and reply.json()["kind"] == "answer", reply.text
            assert reply.json()["text"].startswith("Which plan changed")
            assert await _runs(app) == [] and await _stored(app) == []

    asyncio.run(scenario())


def test_a_called_change_starts_a_run_with_the_name_taken_out(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            reply = await client.post(
                "/chat", json={"text": "@wegotchu My weekly sync is running late till 18:30"}
            )
            assert reply.status_code == 200 and reply.json()["kind"] == "change", reply.text
            await client.get(f"/runs/{reply.json()['run_id']}/stream")
            thread = (await client.get("/thread")).json()["items"]
            assert [(i["kind"], i["text"]) for i in thread] == [
                ("run", "My weekly sync is running late till 18:30")
            ]

    asyncio.run(scenario())


def test_plan_words_skip_busy_only_titles_and_plans_past_a_week(tmp_path, monkeypatch):
    _untouchable(monkeypatch)

    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            for i, (start, visibility) in enumerate(
                [
                    ("2026-12-18T10:00:00Z", "busy_only"),
                    ("2026-12-22T10:00:00Z", "shared"),
                    ("2026-12-23T10:00:00Z", "shared"),
                    ("2026-12-14T10:00:00Z", "shared"),
                ]
            ):
                await household.write(
                    "CREATE (:Commitment {id: $id, title: $title, visibility: $visibility, "
                    "start: datetime($start)})",
                    {
                        "id": f"gate-{i}",
                        "title": ["Oncology", "Violin", "Karate", "Pottery"][i],
                        "visibility": visibility,
                        "start": start,
                    },
                )
            offered = []
            for text in (
                "oncology news",
                "violin news",
                "karate news",
                "pottery news",
                "sophie news",
            ):
                reply = (await client.post("/chat", json={"text": text})).json()
                if reply.get("offer"):
                    offered.append(text)
            assert offered == ["violin news"]

    asyncio.run(scenario())


def test_mock_sorts_an_illness_about_someone_as_a_change():
    from backend.app.agents.chat import sort_message
    from backend.app.llm.client import CallLog
    from backend.app.llm.mock import MockLLM

    async def scenario():
        llm = MockLLM(CallLog(5))
        assert await sort_message("Sophie has a fever", llm) == "change"
        assert await sort_message("Ellie is ill", llm) == "change"

    asyncio.run(scenario())
