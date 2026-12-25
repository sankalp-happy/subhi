# Plan: a controller, call memory and Lookups

Decisions: [ADR 0002](adr/0002-plain-code-decides-what-the-model-sees.md). Words: [GLOSSARY.md](../GLOSSARY.md).

Three pieces of work, each in files nobody else touches, joined by the contract below.

| Piece | Owns | Delivers |
|---|---|---|
| A. Lookups | `lookup.py`, `test_lookup.py` | read-only access to TraceWeave's code and results |
| B. Controller | `brain.py`, `test_brain.py` | what the model sees, the Lookup loop, time limits, flags |
| C. Exam | `test_exam.py` | 10 questions that need a Lookup, with answers proved from the repo |

Then, one after another, because they need all three: join and run every test, ask a Lookup question in `test_call.py`, update `README.md`.

## Contract

`lookup.py`
- `TOOLS`: list of three OpenAI-style function schemas: `search_code(text)`, `read_function(name)`, `read_results(topic)`, where topic is one of `ground_truth`, `study1`, `study2`, `pilot`.
- `look_up(name: str, args: dict) -> str`: runs one. Synchronous, under 0.2 s, at most 12,000 characters (first 4,000, which showed too little of the code). Never raises on bad input: it returns a sentence saying what went wrong.

`brain.py`
- `NOTES`: path of the notes file, read afresh for every question, so a test can point it elsewhere.
- `think(http, question, heard=(), usage=None, past=(), trail=None)`: async generator, as today: `""` first once an answer is certain, then speakable pieces, nothing at all for silence. `past` is a list of text lines about earlier answers. If `trail` is a list, each Lookup is appended as `(name, args, result)`. `usage["cost"]` is the total over all rounds.
- Calls `lookup.look_up(...)` through the module, in a thread, so a test can replace it.

## Done when

- The 31 existing questions still pass, with no invented numbers and first words no slower than before (0.58 s median).
- At least 9 of the 10 new questions are right, each with a real Lookup behind it.
- In no answer does Jarvis say it checked without having done so.
- A Lookup question works out loud in the simulated call.

## Outcome, 25 December 2026

Built and joined. Everything above holds except one: on 10 unseen questions Jarvis got 8, not 9. Both misses were honest ("I couldn't find..."). In the spoken test a Lookup used to start over whenever anyone said anything; it no longer does.
