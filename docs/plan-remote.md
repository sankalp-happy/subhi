# Plan: any repo, called by one request

Decisions: [ADR 0003](adr/0003-jarvis-runs-on-the-hosts-mac-and-is-called-by-request.md), [ADR 0002](adr/0002-plain-code-decides-what-the-model-sees.md). Words: [GLOSSARY.md](../GLOSSARY.md).

Four pieces, each in files nobody else touches.

| Piece | Owns |
|---|---|
| A. Lookups for any repo | `lookup.py`, `adapters/traceweave.py`, `test_lookup.py` |
| B. Getting a repo | `repos.py`, `repos.example.json`, `test_repos.py`, `.gitignore` |
| C. Controller | `brain.py`, `test_brain.py`, `test_exam.py`, `knowledge.md` (deleted) |
| D. Call and service | `call.py`, `server.py`, `test_server.py`, `test_call.py`, `voice.py`, `requirements.txt` |

## Contract

**`lookup.py`**
- `Repo(path, name=None, adapter=None)`: read-only view of one local git repo. `adapter` is the name of a module in `adapters/`, or None.
- `.name` (spoken name), `.path`, `.commit` (short hash, or "" if none).
- `.brief()`: at most 5,500 characters of text for the model: the opening of the README and its other section titles, then the files worth knowing about, with a few words on each where cheap.
- `.tools`: OpenAI-style function schemas: `search(text)`, `read(name)` (a function, class, method or file by its name), plus any from the adapter. An adapter's `NOTE`, if it has one, goes in the brief.
- `.checking`: dict from tool name to what Jarvis says first: "Let me check the code." or, for an adapter's results, "Let me check the results."
- `.look_up(name, args) -> str`: synchronous, at most 12,000 characters, never raises.
- An adapter adds tools a repo needs beyond reading. `adapters/traceweave.py` holds `read_results(topic)`.

**`repos.py`**
- `open_repo(spec=None, ref=None) -> lookup.Repo`: blocking; call it in a thread. `spec` is a saved name from `repos.json` or an https link to a public repo; None means the last one used. Raises `RepoError(message)`, whose message can be shown and spoken.
- `close_repo(repo)`: deletes it if it was downloaded; a saved local folder is never touched.
- `saved() -> list[str]`: the saved names.
- `repos.json` (not committed): `{"traceweave": {"path": "~/projects/traceweave-harness", "adapter": "traceweave", "name": "TraceWeave"}}`.

**`brain.py`**
- `think(http, question, repo, heard=(), usage=None, past=(), trail=None)`: as before, with a `Repo` instead of notes.
- `Jarvis(http, speak, hush, quiet_for, log=print, repo=None, leave=None)`: `.repo` may be set or changed at any time; while it is None, a question gets "I'm still reading the repo, one moment." `leave` is an async function called after "Jarvis, leave" and a spoken goodbye. `.spent` (dollars) and `.answered` (questions) count up over the call.
- `greeting(repo)`: what Jarvis says on arrival; repo may be None.

**`call.py`**
- `attend(url, open_repo, on_status=None, stop=None) -> dict`: joins and prepares the repo at the same time, stays until the end, returns the summary `{"minutes", "questions", "cost", "ended"}`. `open_repo` is a function returning a `Repo` (run in a thread).
- `python call.py LINK [--repo NAME_OR_LINK]` and `python call.py signin` keep working by hand.

**`server.py`**: `python server.py`, on 127.0.0.1 only. Every request needs `Authorization: Bearer $SUBHI_TOKEN` (from `.env`).

| Request | Does |
|---|---|
| `POST /call` `{"meet", "repo"?, "ref"?}` | 202 and the status. The same link again: 200 and the call in progress. Another link: 409 |
| `GET /call` | the status, and after a call its summary |
| `PATCH /call` `{"repo", "ref"?}` | change repo during a call |
| `DELETE /call` | leave |
| `GET /repos` | `{"repos": [...]}`, the saved names, for a phone menu |

The page added more requests later: the README has the full list.

Status: `{"status": "idle|joining|waiting_for_admission|in_call|ended", "meet", "repo": {"name", "commit", "status": "reading|ready|failed"}, "minutes", "questions", "cost", "error"?: {"code", "message"}}`. Error codes: `not_admitted`, `signed_out`, `no_join_button`, `repo_failed` (Jarvis stays and says so), `budget_reached`, `crashed`.

## Done when

- The original 31 questions: at least 28 right with no notes. The `fresh` and `final` Lookup sets: at least 17 of 20 together. No false claims of having checked, no invented numbers.
- Switchboard, from its public link: 8 fresh questions, at least 7 right.
- A hostile repo cannot make Jarvis read anything outside itself.
- One POST brings Jarvis into the simulated call, it answers aloud from a repo, and DELETE and "Jarvis, leave" both end it.

## Outcome, 25 December 2026

Everything above was met: 29 of 31, 18 of 20 and 7 of 8 on the published code, and one request ran a whole simulated call. Still to do: a real Meet call, a real phone, Tailscale.
