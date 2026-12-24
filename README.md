# Subhi

An AI that joins a Google Meet call as its own participant, listens, and answers out loud when someone says its name and asks about one project. The project today is TraceWeave.

Status on 25 December 2026: joining, hearing and being heard are confirmed in a real Meet call. Answering, from the notes and by looking things up in the project, works in a simulated call and has not yet been confirmed in a real one.

Words such as Address, Mention, Correction and Gap have exact meanings here: see [GLOSSARY.md](GLOSSARY.md).

## Run it

Needs a recent macOS with Apple silicon, the Swift compiler (`swiftc`) and Python 3.12. Everything below runs in this folder.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
```

Get [traceweave-harness](https://github.com/sankalp-happy/traceweave-harness), which Lookups read, and set `TRACEWEAVE` to its folder. Without that, Subhi looks for `traceweave-harness` next to the folder that holds this one.

Put an OpenRouter key in `.env` as `OPENROUTER_KEY=...`, then:

```bash
.venv/bin/python call.py signin      # once: sign in to Subhi's own Google account, then quit with Cmd+Q
.venv/bin/python call.py https://meet.google.com/abc-defg-hij
```

Join the call from another device and admit Subhi. Ctrl+C makes it leave. It also leaves after 60 minutes, or after 5 minutes without a sound.

| Say | Subhi |
|---|---|
| "Subhi, what is recall?" | explains |
| "Subhi, confirm that static analysis got 90 percent recall" | corrects you, and says which study |
| "Subhi, check the code: how long can a test run take?" | says "Let me check the code", looks, then answers |
| "Subhi, who funded this?" | says it doesn't have that |
| "I set up Subhi yesterday" | stays silent |
| "Subhi, stop" | stops talking |

## How a question becomes an answer

```
Meet page ──► hook.js ──► ears.swift ──► brain.py ──► OpenRouter
 (Chrome)     sound of    speech to      is it for      model
    ▲         the call    text, on Mac   me? answer       │
    │                                    │  ▲             │
    │                                    ▼  │             │
    │                                  lookup.py          │
    │                             TraceWeave's code       │
    │                                and results          ▼
    └──── hook.js ◄──── voice.py ◄──── sentence by sentence
        fake microphone   Kokoro, on Mac
```

1. **Sound in.** `hook.js` runs in the page before Meet does. Whatever Meet sends to the speakers comes to us instead, so the call does not play aloud on the Mac.
2. **Text.** `ears.swift` cuts the sound at 0.3 s pauses and transcribes each piece twice: once for a good sentence, and once with a hint to listen for the name.
3. **Turn-taking.** The `Subhi` class in `brain.py` acts on a line only if it contains the name, or continues a question asked in the last 6 seconds. It waits if the speaker has carried on, and drops its answer if a new question arrives.
4. **Controller.** Plain code, not a second model, decides what the model sees: the rules, the notes in `knowledge.md`, a one-line map of the project's files, the last 10 lines of the call, every question already answered on this call, and the question. The model answers, asks for a Lookup, or replies `-` to stay silent.
5. **Lookup.** Only if the notes don't settle it, or someone says "check" or "verify". Subhi says "Let me check the code" (or "the results"), and `lookup.py` searches the code, reads a function or file, or reads the recorded results. At most three Lookups and 8 seconds, then it says it couldn't confirm.
6. **Voice.** Each sentence is voiced as soon as it is complete. "Okay, so" plays first, to cover the wait.

| File | Job |
|---|---|
| `knowledge.md` | the notes Subhi answers from first. Edit this to change what it says |
| `brain.py` | the controller: rules, what the model sees, Lookups, turn-taking |
| `lookup.py` | read-only access to TraceWeave's code and recorded results |
| `call.py` | browser, joining, leaving, connecting the parts |
| `hook.js` | sound in and out of the Meet page |
| `ears.swift` | speech to text |
| `voice.py` | text to speech, and how to pronounce odd words |
| `test_brain.py`, `test_lookup.py`, `test_exam.py`, `test_call.py` | the checks below |

## What it remembers

Nothing is saved to disk, and nothing survives the call. The model sees the last 10 lines, its own replies included, plus every question it has answered on this call, the answer, and what it looked up. So "Subhi, what did you say earlier about recall?" works after those lines have gone. There are no speaker names. The transcript and earlier answers help it understand a question; they are never evidence.

## When the notes and the project disagree

The Lookup wins: code settles how something works, recorded results settle numbers. Subhi says "My notes say X, but the code says Y", and the terminal prints `NOTE TO FIX:` so you can correct `knowledge.md`. It is spotted by its wording, so an unusual phrasing can slip past.

Code also stops Subhi from saying it checked something when it didn't, and from saying "that's not in my notes" before it has been told to look.

## What leaves the Mac

With each question, the notes, the lines and answers above and the question go to OpenRouter, limited to providers listed as not collecting data. A Lookup also sends what it found: up to 12,000 characters of code or results, three times at most. It can only read the git-tracked Python files and the recorded results of traceweave-harness. It cannot run or change anything, and TraceWeave-Core is out of reach. Call audio is never sent there. `profile/` holds Subhi's Google session and `.env` holds the key, so share neither. Both are in `.gitignore`.

## Measured so far

| | Result | How |
|---|---|---|
| Questions that need a Lookup, **never seen before** | **8 of 10** right; the other 2 it said it couldn't find. The bar was 9 | `test_exam.py final`, run once |
| Lookup questions already used for fixing | 10 of 10 and 9 of 10 | `test_exam.py`, `test_exam.py fresh` |
| Questions the notes answer | 31 of 31 right, no invented numbers | `test_brain.py`: typed questions, marked by rule |
| False claims to have checked something | none, in all of the above | the same tests |
| Name caught | 30 of 30, and 0 of 60 false alarms | synthetic voices at call quality |
| First sound, from the notes | 0.9 to 1.8 s after the question ends | `test_call.py`, simulated call |
| "Let me check", then the answer | 1.2 to 2.0 s, then 2.6 to 3.8 s | `test_call.py`, two runs |
| Model's first words | about 0.6 s, median | `test_brain.py` |
| Cost | about $0.0001 from the notes, $0.0006 with a Lookup | OpenRouter's own figures |

Read these with care:

- On the first unseen set, before one Lookup could return a whole file, it got 5 of 10. The `final` set has now been seen too: write new questions before claiming a better score.
- The notes, the rules and the accepted spellings of the name were tuned on these same tests, so real voices and new questions will do somewhat worse.
- "First sound" from the notes is the opener "Okay, so". The first real word comes slightly later and has not been timed.

```bash
.venv/bin/python test_brain.py offline   # free: turn-taking, Lookup limits, what the model is sent
.venv/bin/python test_lookup.py          # free
.venv/bin/python test_exam.py key        # free: is the answer key still true of the project?
.venv/bin/python test_brain.py           # half a cent
.venv/bin/python test_exam.py            # under a cent; also "fresh" and "final"
.venv/bin/python test_call.py            # opens a browser window
```

## Known limits

- It repeats a mistake in `knowledge.md` unless it is asked to check.
- Any question containing "check" or "verify" causes a Lookup, even "how do you check that a rename worked?".
- English only, one project, no speaker names.
- Meet can change how it plays sound, or refuse Subhi. It joins openly as an AI and does nothing to get around Meet's bot screening.

## Why it is built this way

- [Only the language model is remote](docs/adr/0001-only-the-language-model-is-remote.md)
- [Plain code decides what the model sees](docs/adr/0002-plain-code-decides-what-the-model-sees.md)
- **A fake call that behaves like Meet.** Three real calls failed with silence while the tests passed, because the fake call was simpler than Meet. Meet decodes the sound itself, leaving the usual audio tracks silent. `test_call.py` now does the same, in a visible window. If Subhi goes deaf again, look at the loudness report `call.py` prints and make the fake call fail first.
- **Two transcribers.** The one that writes better sentences heard a lone "Subhi" as "So be". The other accepts a hint for the name.
- **One short notes file.** It uses about 80% fewer tokens than sending the README and product doc, which keeps it cheap.
