# Plain code decides what the model sees

_Changed by [ADR 0003](0003-jarvis-runs-on-the-hosts-mac-and-is-called-by-request.md): there are no Notes any more. The opening of the repo's README and a list of its files take their place, and Lookups work on any repo._

For each Address, ordinary Python code (the controller, in `brain.py`) chooses what the model is given: the Notes, the last 10 lines of the call, and every question already answered on this call with what was looked up. The model may ask for a Lookup; the controller runs it, limits it and hands back the result. We chose code over a second AI model because a second model would add delay and cost to every question and could itself be wrong, while a fast spoken answer is the point of the project.

## Considered Options

- **A second model as orchestrator**: could judge relevance better, but costs another round trip (about 0.6 s) before every answer.
- **Always send the code**: 128 KB of Python with every question is slower and dearer, and most questions never need it.
- **Always look things up**: in a small timing test, answers with a Lookup began after 1.2 to 2.3 s, against 0.6 to 1.0 s without.

## Consequences

- Lookups are read-only and limited to the traceweave-harness repo. Snippets of its code go to OpenRouter, to providers listed as not collecting data. TraceWeave-Core is off limits.
- At most three Lookups and 8 seconds for one Address, then Jarvis says it couldn't confirm.
- If a Lookup contradicts the Notes, the Lookup wins, Jarvis says so, and the terminal flags the note to fix.
- Nothing is remembered after the call ends.
