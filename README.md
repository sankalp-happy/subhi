# Jarvis

An AI that joins a Google Meet call as its own participant, listens, and answers out loud when someone says its name and asks about a project. The project can be any git repo. You run it on your Mac and send it to a call from a page, on the Mac or your phone, or with one request:

```
POST /call   {"meet": "https://meet.google.com/abc-defg-hij", "repo": "traceweave"}
```

![Jarvis's page during a call: its state, the live transcript, and a box to type a question](docs/page-desktop.png)

It was called Subhi until 25 December 2026, so the repo's address and the `SUBHI_` settings still have that name.

Jarvis is the sun: low while it is free, rising as it joins, and its rings move when somebody speaks.

<img src="docs/page-send.png" width="560" alt="The page before a call: Jarvis is free, a box for the Meet link and a choice of project"> <img src="docs/page-phone.png" width="184" alt="The page on a phone while Jarvis waits to be let in, with what to say to it">

Status on 25 December 2026: joining, hearing and being heard are confirmed in a real Meet call. Being sent by the page or a request, and answering, work in a simulated call and have not yet been confirmed in a real one or from a real phone.

Words such as Address, Mention, Correction and Gap have exact meanings here: see [GLOSSARY.md](GLOSSARY.md).

## Set it up

Needs macOS 26 or later with Apple silicon, Apple's command line tools (`xcode-select --install`) and Python 3.12.

```bash
git clone https://github.com/sankalp-happy/subhi && cd subhi
```

```bash
./jarvis setup
```

It installs everything into this folder (about 2 GB, which can take ten minutes), asks for an [OpenRouter](https://openrouter.ai/keys) key and tests it, opens a browser to sign in once to Jarvis's own Google account, downloads the voice (about 400 MB), and then tries every part. You can stop it and run it again: it carries on, and it is also how you change a key that no longer works. `./jarvis check` does the last step again whenever something seems wrong.

## Use it

```bash
./jarvis add ~/projects/my-app     # once for each repo of yours; public ones need only their link
./jarvis                           # start it, and leave it running
```

`./jarvis list` shows the saved repos, `./jarvis remove NAME` forgets one, and `./jarvis help` lists every command.

The page opens by itself, at once. Jarvis needs about 10 seconds more to load its voice, up to a minute on a busy Mac, but you can already send it. Paste the Meet link, pick a repo and send Jarvis. During the call the page shows what Jarvis hears, says and looks up. If it doesn't catch its name, type the question there and it answers aloud. You can also stop it talking, change the repo or make it leave.

To use the page on your phone, see [docs/phone.md](docs/phone.md). For a two-minute recording that shows all of it, see [docs/demo.md](docs/demo.md).

| Say | Jarvis |
|---|---|
| "Jarvis, what is this project?" | explains |
| "Jarvis, confirm that static analysis got 90 percent recall" | corrects you |
| "Jarvis, check the code: how long can a test run take?" | says "Let me check the code", looks, then answers |
| "Jarvis, who funded this?" | says it couldn't find that |
| "I set up Jarvis yesterday" | stays silent |
| "Jarvis, stop" | stops talking |
| "Jarvis, you can leave now" | says goodbye and leaves |

Jarvis joins and reads the repo at the same time. If Meet makes it ask to join, admit it from another device. It leaves when told to, when the call ends, after 60 minutes, or after 5 minutes without a sound (15 if nobody has spoken yet).

### Try it without a call

```bash
./jarvis ask traceweave "what does static analysis miss?"
./jarvis ask https://github.com/pallets/click --aloud      # keeps going, and speaks
```

### Settings

All optional, one per line in `.env`:

| Line | Changes |
|---|---|
| `SUBHI_BUDGET=1` | the most a month may cost, in dollars |
| `SUBHI_VOICE=bf_emma` | the voice: any of [Kokoro's](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md) whose name starts with `a` (American) or `b` (British) |
| `SUBHI_SPEED=1` | how fast it talks: 1.15 is brisk |
| `SUBHI_MODEL=...` | another model on OpenRouter. It must be able to call tools |
| `SUBHI_MODEL_URL=http://localhost:1234/v1` | a model on this Mac instead, from LM Studio, Ollama or anything else with an OpenAI-style API. Then nothing leaves the Mac |

A model on the Mac needs to be a good one. Gemma 4 E2B started answering in 0.8 s, but got only 5 of the first 10 test questions right.

### Requests

The page uses these, and so can a script. All but `POST /pair` need the `SUBHI_TOKEN` that the first start adds to `.env`:

```bash
curl -s http://127.0.0.1:8787/call \
  -H "Authorization: Bearer $(grep '^SUBHI_TOKEN=' .env | cut -d= -f2)" \
  -d '{"meet": "https://meet.google.com/abc-defg-hij", "repo": "traceweave"}'
```

| Request | Does |
|---|---|
| `POST /call` | joins. `repo` is a name from `repos.json` or a link to a public repo; left out, it is the last one used. `ref`, for links, picks a branch, tag or commit. It can be sent while Jarvis is still waking up; joining then takes longer |
| `GET /call` | says how it is going, and afterwards how long it took and what it cost. `ready` is false while Jarvis is waking up, and `past` has the time, length, questions and cost of the last five calls |
| `PATCH /call` | changes the repo during the call |
| `DELETE /call` | makes Jarvis leave |
| `POST /call/ask` | asks `text` as if someone had said it to Jarvis. `"stop"` stops it talking |
| `GET /call/lines?after=N` | what was heard, said and looked up since line N |
| `GET /repos` | lists the saved names |
| `POST /pair/new`, `POST /pair` | makes a code, and swaps it for the token: this is how "Add a device" works |

## How a question becomes an answer

```
Meet page ──► hook.js ──► ears.swift ──► brain.py ──► OpenRouter
 (Chrome)     sound of    speech to      is it for      model
    ▲         the call    text, on Mac   me? answer       │
    │                                    │  ▲             │
    │                                    ▼  │             │
    │                                  lookup.py          │
    │                               the repo's files      │
    │                                                     ▼
    └──── hook.js ◄──── voice.py ◄──── sentence by sentence
        fake microphone   Kokoro, on Mac
```

1. **Sound in.** `hook.js` runs in the page before Meet does. Whatever Meet sends to the speakers comes to us instead, so the call does not play aloud on the Mac.
2. **Text.** `ears.swift` cuts the sound at 0.3 s pauses and transcribes each piece twice: once for a good sentence, and once with a list of words to expect: the name, and up to 50 names and terms from the repo. Where the second one heard such a word, it is put into the good sentence. Transcribing starts halfway through the pause, so the line is ready when the pause is over.
3. **Turn-taking.** The `Jarvis` class in `brain.py` acts on a line only if it contains the name, or continues a question asked in the last 6 seconds. It waits if the speaker has carried on, and drops its answer if a new question arrives. An "okay", a "Thanks, Jarvis" or a mere Mention doesn't interrupt it.
4. **Quick search.** When the repo is opened, `lookup.py` cuts it into functions and sections and indexes their words. With each question it ranks them (BM25, under a millisecond on a small repo) and hands the best few to the model, so that many answers need no Lookup.
5. **Controller.** Plain code, not a second model, decides what the model sees: the rules, the opening of the repo's README, a list of its main files, the last 10 lines of the call, every question already answered on this call, what the quick search found, and the question. The model answers, asks for a Lookup, or replies `-` to stay silent.
6. **Lookup.** If that doesn't settle it, or someone says "check" or "verify". Jarvis says "Let me check the code", and `lookup.py` searches the repo or reads a function or file. At most three Lookups and 8 seconds, then it says it couldn't confirm.
7. **Voice.** Each sentence is voiced as soon as it is complete. "Okay, so" plays first, to cover the wait. Code is read the way a person would say it (`TW_TIMEOUT` as "TW timeout", `sandbox.py` as "sandbox dot pie"), while the page shows it as written.

| File | Job |
|---|---|
| `jarvis`, `cli.py` | the commands |
| `server.py` | the requests, the token, the monthly budget, one call at a time |
| `page.html`, `icon.png`, `manifest.json` | the page, and its icon and name on a phone's home screen |
| `font/` | the page's typeface, Familjen Grotesk, under its own open licence (`font/OFL.txt`) |
| `call.py` | browser, joining, leaving, connecting the parts |
| `repos.py` | turns a saved name or a link into a local folder, and deletes downloads afterwards |
| `lookup.py` | read-only access to any git repo: the brief, the quick search and the Lookups |
| `adapters/` | extra Lookups for a repo that needs them |
| `brain.py` | the controller: rules, what the model sees, Lookups, turn-taking |
| `hook.js` | sound in and out of the Meet page |
| `ears.swift` | speech to text |
| `voice.py` | text to speech, and how to pronounce odd words |
| `test_*.py` | the checks below |

## Which repos work

Any git repo with text in it, up to 200 MB if it has to be downloaded. Jarvis can pull out one function, class or method in Python, JavaScript, TypeScript, Go, Rust, Java, Kotlin, C#, C, C++, Swift, Ruby, PHP and shell. Python is the most exact, because it is properly parsed; the others go by patterns and brackets, and Go, Kotlin and C# have only been tried on small samples. In any other language it goes by indentation, which is rougher.

A public repo needs only its link (GitHub, GitLab, Bitbucket or Codeberg). For a private one, clone it yourself and save the folder with `./jarvis add`. Try either before a call with `./jarvis ask NAME_OR_LINK`.

An **adapter** is a small Python file in `adapters/`, named in `repos.json`, for a repo whose answers can't simply be read. TraceWeave has one, because its scores are worked out from hundreds of recorded runs. Most repos need none, and a repo can never bring its own.

## What it remembers

Nothing said in a call is saved to disk. The page can show the last 200 lines while the call lasts; the service keeps them in memory only and drops them when it ends. (Started by hand with `./jarvis call`, the lines are printed in your terminal, which keeps them as long as it is open.) Only the time, length, number of questions and cost of each call are kept, in `build/calls.jsonl`, and the page shows the last five. The model sees the last 10 lines, its own replies included, plus every question it has answered on this call, the answer, and what it looked up. So "Jarvis, what did you say earlier about recall?" works after those lines have gone. There are no speaker names. The transcript and earlier answers help it understand a question; they are never evidence.

## When it doesn't know

Jarvis has no notes of its own, so there is nothing to go stale. If the README and the code disagree, the code wins and it says so. If a Lookup doesn't settle the question, it says it couldn't find that.

Code, not only the prompt, stops Jarvis from saying it checked something when it didn't, and from saying it doesn't know before it has looked.

## What leaves the Mac

With each question, the README's opening, the file list, what the quick search found (up to 4,500 characters), the lines and answers above and the question go to OpenRouter, limited to providers listed as not collecting data. If the first provider says nothing for 1.5 s, others on that list are sent the same, and the first to answer wins. A Lookup also sends what it found: up to 12,000 characters, three times at most. Call audio is never sent there. **So parts of a private repo do leave the Mac: be sure that is allowed before using one from work.**

## How it is kept safe

- **The service** listens on this Mac only, wants the token for every request except the page itself, its typeface, icon and name, and refuses requests from any web page but its own. Tailscale is what lets your own devices in.
- **Pairing.** A device gets the token by typing a 6-digit code that works once, for 10 minutes and 5 tries. A paired device can put Jarvis in a call, read what it hears and spend your credit. To unpair them all, delete the `SUBHI_TOKEN` line from `.env` and start again.
- **The page** shows everything from a call or a repo as plain text, and may load nothing from anywhere else.
- **The bill** stops at `SUBHI_BUDGET` dollars a month (in `.env`, $1 if missing). It can be passed by a cent or so, and calls started by hand don't count.
- **A repo is not trusted.** Nothing in it is ever run. Only git-tracked files inside its own folder are read, never symbolic links, and never files such as `.env` or private keys. What looks like a key or password is masked.
- **Downloads** are one commit, at most 60 seconds and 200 MB, and are deleted after the call.
- `profile/` holds Jarvis's Google session and `.env` holds the key and the token, so share neither. Both are in `.gitignore`, and so is `repos.json`.

## Measured so far

| | Result | How |
|---|---|---|
| **New questions**, 8 on TraceWeave and 8 on Switchboard, written by a separate AI agent that hadn't read Jarvis's rules, and asked once | 16 right, no invented numbers | `test_exam.py unseen` |
| TraceWeave, 31 typed questions | 30 right as marked (28 needed), no invented numbers | `test_brain.py` |
| TraceWeave, 20 questions that need a Lookup | 19 right (17 needed) | `test_exam.py both` |
| Switchboard, 8 questions, no adapter | 7 right (7 needed), before the quick search | `test_exam.py switchboard` |
| False claims to have checked something | none, in all of the above | the same tests |
| Request to being in the call | about 4 s, with the voice loaded | `test_call.py`, simulated call |
| "Let me check", then the answer | 1.2 to 1.7 s, then 2.8 to 2.9 s after the question | `test_call.py`, one run |
| Reading a repo | under 0.3 s for a small one, about 3 s for 3,600 files; a small download adds 2 to 3 s | `test_lookup.py`, `test_repos.py` |
| Project words heard right, such as PyCG or toolz | 44 of 55, against 15 without the list of words | `test_ears.py`, synthetic voices at call quality |
| Sentences full of code, understood when read aloud | 28 of 32, against 18 before it was put into words | the transcriber, on Jarvis's own voice |
| Name caught | 40 of 40, with no false alarm in 45. "Subhi" got 28 of 40. With noisier, quieter speech in 8 voices: 44 of 48, most misses one Indian voice | the same. The noisy set was run once and is not in the repo |
| Cost | $0.0003 to $0.0018 a question | OpenRouter's own figures |

Read these with care:

- These are one run each, of a model that varies. Earlier runs of nearly the same code gave 28 to 30 and 17 to 18. Those two were last run just before the latest changes to turn-taking and the rules.
- The rules were tuned after reading answers to the older questions, so only the new ones are a fair test, and 16 is not many. They have now been used once. Write others before claiming a better score.
- In that run half the questions needed no Lookup. When one was needed, the answer came a median of 4.9 s after "Let me check", on a busy Mac.
- The marking is by rule. Reading the answers found mistakes it had passed, and one good answer it had failed.
- With no notes, more questions need a Lookup, so more answers start with "Let me check the code".

```bash
# free
.venv/bin/python test_brain.py offline   # turn-taking, Lookup limits, leaving, what the model is sent
.venv/bin/python test_lookup.py          # any repo, hostile ones included
.venv/bin/python test_repos.py           # links and downloads
.venv/bin/python test_server.py          # the requests
.venv/bin/python test_cli.py             # the commands, and what they say when something is wrong
.venv/bin/python test_voice.py           # how code is read aloud; add "voice" to have it transcribed
.venv/bin/python test_ears.py            # how well it hears; two minutes or so
.venv/bin/python test_exam.py key        # is the answer key still true of the project?
.venv/bin/python test_call.py joining    # what can go wrong with a call; four minutes, opens browser windows
# one or two cents in all
.venv/bin/python test_brain.py
.venv/bin/python test_exam.py both
SWITCHBOARD=/path/to/switchboard .venv/bin/python test_exam.py switchboard    # or: unseen
.venv/bin/python test_call.py            # one request, three spoken questions, a typed one, "Jarvis, leave"
```

The TraceWeave tests expect [traceweave-harness](https://github.com/sankalp-happy/traceweave-harness) in `~/projects/`.

## Known limits

- The Mac must be awake and online, and there can be one call at a time.
- Search matches words, not meaning, though it does see that "opening connections" and `openConnection` are the same. So a question in other words than the repo's can end in "I couldn't find that".
- It believes a README that is wrong or unclear unless it has a reason to look further.
- Hiding keys and passwords works by pattern. An unusual one can get through, so don't rely on it.
- English only, and no speaker names.
- If its page crashes or Meet loses the connection, Jarvis goes back into the same call, at most twice, and may have to be let in again. It misses what was said meanwhile and drops the answer it was giving. It does not go back after being removed, or after the call has ended.
- If the transcriber fails more than three times in a call, Jarvis says it can't hear and leaves.
- Meet can change how it plays sound, or refuse Jarvis. It joins openly as an AI and does nothing to get around Meet's bot screening. Telling signed out, refused, removed and disconnected apart rests on guesses about Meet's page, tested only on a simulated one. When joining fails, the message quotes what Meet showed.

## Why it is built this way

- [Only the language model is remote](docs/adr/0001-only-the-language-model-is-remote.md)
- [Plain code decides what the model sees](docs/adr/0002-plain-code-decides-what-the-model-sees.md)
- [Jarvis runs on the Host's Mac and is called by a request](docs/adr/0003-jarvis-runs-on-the-hosts-mac-and-is-called-by-request.md)
- **A fake call that behaves like Meet.** Three real calls failed with silence while the tests passed, because the fake call was simpler than Meet. Meet decodes the sound itself, leaving the usual audio tracks silent. `test_call.py` now does the same, in a visible window. If Jarvis goes deaf again, look at the loudness report `call.py` prints and make the fake call fail first.
- **Two transcribers.** The one that writes better sentences can hear "Jarvis" as "Jada" in a noisy call. The other accepts words to expect, but writes worse sentences.
