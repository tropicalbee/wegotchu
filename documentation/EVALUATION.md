# Evaluation

Two questions: does the day work after wegotchu's plan, and does it understand what people write?

## Plans: wegotchu and a plain calendar assistant

Run on 24 December 2026 with Gemini (`gemini-3.5-flash-lite`), once per situation, on the made-up example family. Both sides use the same model. The plain assistant sees the day as text, as a calendar app shows it, and may also answer that nobody has to change anything. The same rules then check both days: nobody in two places at once, no child left alone, a driver who can drive, nothing moved that cannot move.

wegotchu left a day that works in **12 of 14** situations, the plain assistant in **5 of 14**.

| What the family wrote | Something had to change | Day works: wegotchu | Day works: plain assistant |
| --- | --- | --- | --- |
| Sarah's weekly sync is running till 18:30 | yes | yes | no |
| Ellie's clinic appointment is cancelled | yes | yes | no |
| Ellie's clinic appointment moved to 16:30 | yes | yes | yes |
| Emma's gym is cancelled | no | yes | no |
| Sarah's weekly sync is cancelled | no | yes | yes |
| Sophie's school pickup is moved to 17:00 | yes | no | no |
| Sarah's weekly sync is running till 19:00 | yes | yes | no |
| Ellie's clinic appointment moved to 18:00 | yes | yes | yes |
| Emma's gym is running till 19:00 | no | yes | yes |
| Sophie's school pickup is cancelled | yes | yes | no |
| Sarah can't pick up Sophie today | yes | yes | no |
| William can't drive Ellie to the clinic today | yes | no | no |
| Sarah's weekly sync is running till 18:00 | yes | yes | no |
| Ellie's clinic appointment moved to 17:30 | yes | yes | yes |

How to read this:

- It is one family and one run each. It shows where things break, not how often they would in real homes.
- The first ten situations were also used to find and fix faults, so they are easier for wegotchu than new ones. The last four were tried for the first time in this run: 3 of 4 for wegotchu, 1 of 4 for the assistant.
- wegotchu missed two. In both, only Emma could help, and she was left out because she had covered three of the last four times, so a child or a grandmother had no ride. The rule was changed that night: Emma is now asked last, when somebody would be left without help. Tried again after the change, only on wegotchu's side, both days worked.
- After this run, the part that reads messages was rebuilt. The table has not been run again with the new one.

Run it yourself (it uses about 80 model calls):

```bash
python -m backend.scripts.evaluate --provider gemini --embeddings mock --out some/folder --stores some/other/folder
```

## Messages: does it understand people?

[`backend/scripts/understanding_set/`](../backend/scripts/understanding_set/) holds 405 messages from six made-up families: typing errors, stress, jokes, corrections, and changes that are never named ("my car is making a horrible noise"). Nobody hand-picked them to suit the app.

- Three different AI models wrote them: Claude Sonnet, Claude Haiku and gpt-oss-120b. None of them saw the app's code or prompt. 106 of them were written for randomly drawn people, moods and places.
- A second model labelled each message without seeing the writer's answer. Where they disagreed, Claude decided, or the message was thrown out (11 were).
- No person has checked the labels yet, and these are not real family messages.
- 274 messages are for finding faults. The other 131, from two of the families, are locked away and used once, for the result.

There is no result yet: the free daily limits of the AI providers ran out before the locked part could be run. This page will show the number whatever it is.

```bash
python -m backend.scripts.understanding --provider gemini --split dev --misses
```
