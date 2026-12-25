# Evaluation

Two questions: does the day work after wegotchu's plan, and does it understand what people write?

## Plans: wegotchu and a plain calendar assistant

Run on 25 December 2026 with Gemini (`gemini-3.5-flash-lite`), once per situation, on the made-up example family. Both sides use the same model. The plain assistant sees the day as text, as a calendar app shows it, and may also answer that nobody has to change anything. The same rules then check both days: nobody in two places at once, no child left alone, a driver who can drive, nothing moved that cannot move.

wegotchu left a day that works in **12 of 14** situations, the plain assistant in **8 of 14**.

| What the family wrote | Something had to change | Day works: wegotchu | Day works: plain assistant |
| --- | --- | --- | --- |
| Sarah's weekly sync is running till 18:30 | yes | yes | no |
| Ellie's clinic appointment is cancelled | yes | yes | yes |
| Ellie's clinic appointment moved to 16:30 | yes | yes | yes |
| Emma's gym is cancelled | no | yes | yes |
| Sarah's weekly sync is cancelled | no | yes | yes |
| Sophie's school pickup is moved to 17:00 | yes | no | no |
| Sarah's weekly sync is running till 19:00 | yes | yes | no |
| Ellie's clinic appointment moved to 18:00 | yes | yes | yes |
| Emma's gym is running till 19:00 | no | yes | yes |
| Sophie's school pickup is cancelled | yes | yes | yes |
| Sarah can't pick up Sophie today | yes | yes | no |
| William can't drive Ellie to the clinic today | yes | no | no |
| Sarah's weekly sync is running till 18:00 | yes | yes | no |
| Ellie's clinic appointment moved to 17:30 | yes | yes | yes |

In six of these, somebody else had to take over a job: the four with Sarah running late or unable to pick up Sophie, the earlier pickup, and William's drive. wegotchu solved four of the six, the plain assistant none. The assistant does well when an event is only cancelled or moved.

How to read this:

- It is one family and one run each. It shows where things break, not how often they would in real homes.
- All fourteen situations have been used to find and fix faults, so they are easier for wegotchu than new ones.
- wegotchu missed two: the earlier pickup and William's drive. It found no plan for either and said so.
- Until 25 December this page said 5 of 14 for the assistant. That was too low: when the family wrote that the gym was cancelled and the assistant answered "drop the gym", our checker counted it as a mistake, and it read the assistant's times in the wrong time zone. Both are fixed.
- With Groq (`openai/gpt-oss-120b`), the daily limit ended the run after 11 situations. wegotchu solved 10 of them. The assistant's stored answers, judged with the corrected checker, solved 6.

Run it yourself (it uses about 90 model calls):

```bash
python -m backend.scripts.evaluate --provider gemini --embeddings mock --out some/folder --stores some/other/folder
```

## Messages: does it understand people?

[`backend/scripts/understanding_set/`](../backend/scripts/understanding_set/) holds 405 messages from six made-up families: typing errors, stress, jokes, corrections, and changes that are never named ("my car is making a horrible noise"). Nobody hand-picked them to suit the app.

- Three different AI models wrote them: Claude Sonnet, Claude Haiku and gpt-oss-120b. None of them saw the app's code or prompt. 106 of them were written for randomly drawn people, moods and places.
- A second model labelled each message without seeing the writer's answer. Where they disagreed, Claude decided, or the message was thrown out (11 were).
- No person has checked the labels yet, and these are not real family messages.
- 274 messages are for finding faults. The other 131, from two of the families, were kept away while the rules were changed and then scored once per model.

Results on the 131 locked messages, 25 December 2026:

| Model | Right | Asked back | Ignored | Did the wrong thing |
| --- | --- | --- | --- | --- |
| Gemini, `gemini-3.5-flash-lite` | 109 (83%) | 5 (4%) | 0 | 17 (13%) |
| NVIDIA, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | 89 (68%) | 16 (12%) | 6 (5%) | 20 (15%) |

25 of the 131 are dangerous if misread, for example a child nobody picks up. Gemini got 22 of them right, asked back once and did the wrong thing twice. NVIDIA's model got 14 right, asked back 7 times, ignored one and did the wrong thing three times.

- The model matters a lot. The prompt and the rules in code were the same for both.
- "Did the wrong thing" means the app would start working on the wrong change. Nothing reaches a calendar before the people affected approve the plan.
- Groq was not scored: its free plan allows 100 requests a day.

```bash
python -m backend.scripts.understanding --provider gemini --split dev --misses
```
