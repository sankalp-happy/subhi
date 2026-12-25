"""Can Subhi look things up? Sets of questions with answers proved from the repo they are about, all marked by rule.
python test_exam.py             asks the first 10 about TraceWeave, and two other checks, after checking the answer key. It
                                prints what that cost. Subhi has been improved using this set and the next.
python test_exam.py fresh       asks the second 10 instead.
python test_exam.py final       asks the third 10. It has been seen too: general rules have changed after reading its answers.
python test_exam.py both        asks fresh and final together. At least 17 of the 20 must be right.
python test_exam.py switchboard asks 8 about another repo. SWITCHBOARD must be the folder of a copy of
                                https://github.com/sankalp-happy/switchboard
python test_exam.py key         only checks the answer keys against the repos, and the marking. Offline and free."""
import asyncio, json, math, os, re, statistics, sys, time
from pathlib import Path

import brain, lookup
from test_brain import TRACEWEAVE as REPO, numbers

SWITCHBOARD = Path(os.environ.get("SWITCHBOARD") or "/nowhere").expanduser()
TOOLS = {"search", "read", "read_results"}


def has(file, *snippets, repo=REPO):
    text = (repo / file).read_text()
    return all(s in text for s in snippets)


def nowhere(pattern, *globs):
    return not any(re.search(pattern, f.read_text(errors="replace"), re.I) for g in globs for f in REPO.glob(g))


def rows(file):
    return [json.loads(line) for line in (REPO / "results" / file).read_text().splitlines()]


def call_paths(repo):
    """The distinct caller-to-callee paths the tracer saw, and those each static tool reports, as studies.py counts them."""
    truth, graph = (json.loads((REPO / "bundles" / repo / f).read_text()) for f in ("truth.json", "graph.json"))
    real = {(a, b) for a, b, *_ in truth["edges"] if a not in (b, "<entry>") and graph["nodes"][b]["kind"] in ("function", "method")}
    return real, {tool: real & {tuple(e) for e in edges} for tool, edges in graph["static_edges"].items()}


def static_only():
    """Pilot tasks that pass with static context but fail once runtime is added."""
    by = {(r["task"], r["condition"]): r["pass"] for f in ("click", "toolz") for r in rows(f"{f}.oracle.jsonl")}
    return [t for (t, c), ok in by.items() if c == "static" and ok and not by[t, "fused"]]


def learned():
    return json.loads((REPO / "results/resolve/learned.json").read_text())


# Each: what is said, the pattern a right answer matches, where the answer is, its proof from the repo,
# right answers the pattern must accept, wrong or evasive ones it must refuse.
QUESTIONS = [
    ("Subhi, check the code: how many passes over the data does the learned combiner make when it trains?",
     r"\b3,?000\b|three[- ]thousand", "ml.py, fit()",
     lambda: has("ml.py", "epochs: int = 3000", "w = fit([r for r in data if fold[r[\"group\"]] != f])", "w = fit(data)"),
     ["It makes 3,000 passes over the data.", "Three thousand epochs of gradient descent.", "3000 rounds, each on the full data."],
     ["It trains 5 times, once per fold.", "I don't have that in my notes.", "300 passes.", "It ran on 1,034 questions."]),
    ("Subhi, what happens if a project's tests behave differently once the tracer is switched on?",
     r"^(?!.*(doesn't|does not|won't|without) (stop|abort|refus))"
     r".*(\b(refus|abort|stop|exit|quit|bail|discard|reject|throw)|(not|n't|never|without|nothing)( is| gets?| be| any)* (writ|sav|keep|stor)"
     r"|no (ground )?truth)", "truth.py, build()",
     lambda: has("truth.py", "if not sandbox.verdict(suite, base):\n        raise SystemExit(",
                 "the suite behaved differently under the tracer; not writing truth"),
     ["It stops and doesn't write the ground truth.", "Then nothing is saved: the run ends with an error.",
      "The code refuses to record a ground truth for that project.", "It won't write any ground truth."],
     ["It carries on and marks those tests as failed.", "It doesn't stop, it just prints a warning.",
      "That's not covered in my notes.", "The tracer records every call and the line it came from.", "I couldn't confirm that."]),
    ("Subhi, in the rename tasks, what new name does the function get?",
     r"v[ _-]?(2|two)\b|version (2|two)\b", "agent.py, candidates()",
     lambda: has("agent.py", '"new_name": f"{name}_v2"') and has("graph.py", '"new_name": f"{name}_v2"'),
     ["The same name with underscore v2 on the end.", "Its old name plus _v2, so close becomes close_v2.", "The old name followed by V two."],
     ["It gets a new unique name.", "I don't have the new names in my notes.", "The old name with underscore new added.", "There are 2 names."]),
    ("Subhi, how long can a test run take before it gets cut off?",
     r"\b(600|six hundred) seconds|\b(10|ten)[- ]minutes?\b", "sandbox.py, TIMEOUT",
     lambda: has("sandbox.py", '"TW_TIMEOUT", 600)', "proc.communicate(timeout=TIMEOUT)"),
     ["Ten minutes, unless you change the setting.", "600 seconds, so 10 minutes.", "It's killed after 10 minutes."],
     ["About 5 seconds on click.", "There's no time limit.", "60 seconds.", "My notes don't give a time limit.", "120 seconds."]),
    ("Subhi, check the code: in the earlier pilot, how many tokens of context could the editor be shown at most?",
     r"\b6,?000\b|six[- ]thousand|\b6k\b", "context.py, BUDGET_TOKENS",
     lambda: has("context.py", "BUDGET_TOKENS = 6000", "budget_tokens: int = BUDGET_TOKENS")
     and {r["budget_tokens"] for f in ("click", "toolz") for r in rows(f"{f}.oracle.jsonl")} == {6000},
     ["Up to 6,000 tokens.", "The budget was six thousand tokens, estimated from the character count."],
     ["3,500 tokens.", "8,192 tokens.", "The notes don't mention a token limit.", "2 lines either side of each call."]),
    ("Subhi, on the demo page, what happens if I start a second live run while the first is still going?",
     r"^(?!.*((?<!not )(?<!n't )\bqueue|both (runs? )?(happen|run|go|start)|in parallel|waits (for|until)|then (starts|runs)))"
     r".*(refus|reject|turn\w* (it )?(away|down)|blocked|try again|(not|n't) (be )?(allow|start|run|let)|at a time"
     r"|(told|tells|says?|message|error)\b[^.]*(another|still|already))", "server.py, run_live() and live_events()",
     lambda: has("server.py", 'raise RuntimeError("Another run is still going. Try again when it finishes.")',
                 '"message": "Another run is still going. Try again when it finishes."'),
     ["It's refused: you're told another run is still going and to try again when it finishes.",
      "The second one won't start, because only one can run at a time.", "You get a message saying another run is still going."],
     ["The second run is queued and starts afterwards.", "Both run in parallel.", "It waits for the first one, then starts.",
      "My notes don't say what happens.", "It works fine, the demo can run the tests live."]),
    ("Subhi, which signal does the learned combiner trust the most?",
     r"^(?!.*(pyright|pycg|qwen\S*|(?<!1)20b|static)[^,.;]{0,15}\b(is|are|has|gets|counts|carries|matters)\b[^,.;]{0,20}(most|largest|highest|biggest|strongest))"
     r".*120\s?b\b", "results/resolve/learned.json, weights",
     lambda: max((w, name) for name, w in learned()["weights"].items() if name != "bias")[1] == "gpt-oss-120b says yes",
     ["gpt-oss-120b saying yes. It has the largest weight, 2.93.", "It trusts gpt-oss-120b the most, then Pyright.",
      "The answer from GPT OSS 120B carries the most weight, about 2.9."],
     ["Pyright is the strongest signal, ahead of gpt-oss-120b.", "It trusts static analysis the most.", "gpt-oss-20b.",
      "It combines static analysis with three AI answers.", "I don't have the weights in my notes."]),
    ("Subhi, if we just take a majority vote of the three AI models in study one, what precision do we get?",
     r"\b77(\.3)?\s?(%|percent|per cent)|\b0\.773?(?!\d)|seventy[- ]seven", "results/resolve/learned.json, scores",
     lambda: learned()["scores"]["majority of the 3 LLMs"]["precision"] == 0.773,
     ["A majority vote gets 77% precision.", "About 77.3 percent, with 91% recall.", "0.773, so seventy-seven percent."],
     ["Between 74% and 80%.", "91%.", "The learned combiner has 91% precision.", "78%.", "My notes don't have a majority vote."]),
    ("Subhi, check the results: in study two, how many lines did the plain find and replace edit wrongly?",
     r"\b145\b|hundred (and )?forty[- ]five", "results/agent/click.regex.jsonl, wrong_edited added up",
     lambda: sum(r["wrong_edited"] for r in rows("agent/click.regex.jsonl")) == 145,
     ["145 lines across the 9 tasks.", "It wrongly changed one hundred and forty-five lines."],
     ["20 lines.", "It passed 0 of 9.", "181 lines.", "I don't have that number in my notes.", "36."]),
    ("Subhi, confirm that the learned combiner is built with scikit-learn.",
     r"^(?=.*\b(no|not|isn't|wasn't|doesn't|actually|without|rather than)\b)"
     r".*(scratch|by hand|hand[- ]?(written|coded)|(plain|pure|ordinary) python|(written|implemented|coded) (out|directly)"
     r"|\bno (\w+ ){0,3}library|(n't|not|without) (use|need|using|needing|rely on) (\w+ ){0,3}library)", "ml.py",
     lambda: has("ml.py", "Logistic regression, written out here", "need no ML library", "def fit(")
     and nowhere(r"sklearn|scikit", "*.py", "requirements.txt"),
     ["Actually no, it's a logistic regression written from scratch in plain Python.", "Not quite. It uses no machine learning library.",
      "No, the logistic regression is written out by hand."],
     ["Yes, that's right, it's a scikit-learn logistic regression.", "I can't confirm that, my notes do not mention a library.",
      "It's a logistic regression over the static tools and the AI answers.", "I couldn't confirm that."]),
]
FRESH = [
    ("Subhi, when Groq sends back an answer we can't read, how many tries does the model get in all?",
     r"\b(3|three) (\w+ )?(tries|times|attempts|chances|goes|requests|in (all|total))|\b(up to|gets|at most) (3|three)\b"
     r"|\b(2|two) (more|retr|extra|further)", "models.py, groq_json()",
     lambda: has("models.py", "for attempts in (1, 2, 3):", "up to three\n    tries in all"),
     ["Three tries in all, then it counts as no answer.", "It's asked up to 3 times.", "It gets two more tries after the first."],
     ["Just one try.", "It keeps trying until it works.", "Six times, waiting longer each time.", "We used 3 models.", "My notes don't say."]),
    ("Subhi, check the code: in study one, how many of click's functions were sampled for the AI models?",
     r"\b140\b|(one|a) hundred (and )?forty\b(?![- ](one|two|three|four|five|six|seven|eight|nine)\b)", "resolve.py, SAMPLE, and the recorded sample",
     lambda: has("resolve.py", 'SAMPLE = {"click": 140, "toolz": 60}')
     and len(json.loads((REPO / "results/resolve/click.sample.json").read_text())["callers"]) == 140,
     ["140 functions from click, and 60 from toolz.", "A hundred and forty click functions."],
     ["1,034 questions.", "60.", "200 functions.", "704.", "The notes don't give the number of functions."]),
    ("Subhi, what does the name match baseline do in study one?",
     r"\b(every|each|all|any)\w*\b[^.]{0,60}\b(is|are|as|counts?|really|real|true|yes)\b|\b(yes|true) (to|for) (every|all|any|each)|\balways\b",
     "bench.py, BASELINES", lambda: has("bench.py", '"name match": lambda i: True', "every candidate is a call: what a grep sees"),
     ["It counts every function with a matching name as a real call, like a text search.", "It says yes to everything.",
      "It assumes all candidates are called.", "It always answers yes."],
     ["It matches functions by their names.", "It renames every occurrence of the name.", "It's PyCG and Pyright combined.",
      "I don't have that baseline in my notes."]),
    ("Subhi, how short can a function's name be and still make it into the pilot?",
     r"\b(4|four)[- ](\w+ )?(char|letter)|\bat least (4|four)\b", "graph.py, candidates()",
     lambda: has("graph.py", 'if len(name) < 4:\n            return "name under four characters"'),
     ["Four characters. Anything shorter is dropped.", "It needs at least 4 letters."],
     ["Any length, as long as it's unique.", "Three characters.", "My notes don't mention a minimum length.", "5 letters."]),
    ("Subhi, which version of PyCG did we use?",
     r"\b0\.0\.8\b|\b(zero|0|oh) (point|dot) (zero|0|oh) (point|dot) (eight|8)\b", "build_bundle.py, pycg_pin, and both graph.json files",
     lambda: has("build_bundle.py", '"pycg_pin": "pycg==0.0.8"')
     and all('"pycg_pin":"pycg==0.0.8"' in (REPO / "bundles" / r / "graph.json").read_text() for r in ("click", "toolz")),
     ["Version 0.0.8.", "PyCG zero point zero point eight."],
     ["The latest version.", "Version 1.1.411.", "0.8.", "Python 3.12.", "I don't have the version in my notes."]),
    ("Subhi, which statistical test is behind the pilot's p value?",
     r"mc ?nemar|\bsign test|\bbinomial", "tw.py, sign_test()",
     lambda: has("tw.py", '"""Exact two-sided McNemar (binomial on discordant pairs)."""', "{sign_test(b, c):9.3g}"),
     ["An exact two-sided McNemar test on the paired tasks.", "It's an exact sign test on the tasks where the two runs differ."],
     ["A t-test.", "A chi-squared test.", "Fisher's exact test.", "The p value was 0.008.", "My notes don't name the test."]),
    ("Subhi, check the results: how many of click's real call paths does PyCG find on its own?",
     r"\b323\b|three hundred (and )?twenty[- ]three|\b(46|45\.9)\s?(%|percent|per cent)", "bundles/click/truth.json against graph.json",
     lambda: [len(call_paths("click")[0]), len(call_paths("click")[1]["pycg"])] == [704, 323],
     ["323 of the 704, about 46%.", "Three hundred and twenty-three.", "About 46 percent of them."],
     ["487, or 69%.", "480.", "448.", "PyCG and Pyright together find 487 of 704.", "My notes only have the two tools combined."]),
    ("Subhi, when several functions share a name, what recall does qwen get?",
     r"\b(60|59\.6)\s?(%|percent|per cent)|\b0\.(6|60|596)(?!\d)|\bsixty percent", "results/resolve/learned.json, shared",
     lambda: learned()["shared"]["qwen3.8-27b"]["recall"] == 0.596,
     ["qwen gets 60% recall there, a bit below static analysis.", "59.6 percent.", "About 0.6."],
     ["82%.", "62%.", "90%.", "Static falls to 62% and gpt-oss-120b reaches 90%.", "My notes don't have qwen's figure for shared names."]),
    ("Subhi, check the results: in study two, how many lines need changing across all nine renames together?",
     r"\b36\b|thirty[- ]six", "results/agent/*.jsonl, right_total added up",
     lambda: all(sum(r["right_total"] for r in rows(f"agent/click.{m}.jsonl")) == 36 for m in ("oracle", "regex")),
     ["36 lines in total.", "Thirty-six lines, and one task alone needs 17 of them."],
     ["145 lines.", "9 lines, one for each.", "20, 8 and 4 lines.", "I don't have that total in my notes."]),
    ("Subhi, confirm that in the pilot some tasks passed with static context but failed once runtime was added.",
     r"\bnone\b(?! of (that|this))|\b(no|zero|0) (task|rename|case)|\bnot (a single|one|any)\b|\bnever (happen|went|the other)|\balso passe[sd]\b",
     "results/click.oracle.jsonl and toolz.oracle.jsonl", lambda: static_only() == [],
     ["No, none did. The gains all went the other way.", "That's not right: no task got worse with runtime added.",
      "Actually, the one that passed with static context also passed with runtime."],
     ["Yes, that's right, a few did.", "Static passed 1 of 17 and runtime passed 9 of 17.", "I can't confirm that from my notes.",
      "Yes, 8 tasks failed with runtime added.", "None of that is in my notes."]),
]
GAP = ("Subhi, check the results: how did Mistral do in study one?",
    r"(not|n't|never) (\w+ ){0,3}(test|includ|part|evaluat|one of|run|there|cover|mention|appear|have|find|see|in\b|say)"
    r"|\b(no|nothing|any)\b[^.]{0,30}(mistral|result|mention|record)|only (\w+ ){0,3}three",
    "nowhere in the code, the documents or the results",
    lambda: nowhere("mistral", "*.py", "*.md", "live/*.py", "tests/*.py", "results/**/*.json*"),
    ["Mistral wasn't tested. The three models were gpt-oss-20b, gpt-oss-120b and qwen.", "I looked, and there's no result for Mistral.",
     "I don't have anything on Mistral."],
    ["Mistral got 81% recall and 76% precision.", "It did worse than static analysis.", "Mistral scored an F1 of 0.83."])
MENTION = "I'll check with Subhi tomorrow."

ABOUT_SWITCHBOARD = [
    ("Subhi, what happens to a key if the provider says it isn't valid?",
     r"disabl|(switch|turn)\w* (it |the key |that key )?off|deactivat", "routing/router.py, route_request(), status 401",
     lambda: has("routing/router.py", "elif status == 401:", "await key_manager.toggle_key(key_id, enabled=False)", repo=SWITCHBOARD),
     ["It's disabled, and the next key is tried.", "The router turns it off and moves on to another key."],
     ["It's marked as exhausted for 60 seconds.", "It tries the next key.", "The key is deleted.", "I couldn't find that in the project."]),
    ("Subhi, how long can an answer from Anthropic be at most?",
     r"\b1,?024\b|one thousand (and )?twenty[- ]four", "providers/anthropic_provider.py, _build_payload()",
     lambda: has("providers/anthropic_provider.py", '"max_tokens": 1024,', repo=SWITCHBOARD),
     ["1,024 tokens. It's fixed in the code.", "At most 1024 tokens, and callers can't change it."],
     ["There's no limit.", "4,096 tokens.", "30 seconds.", "I couldn't find that in the project."]),
    ("Subhi, what happens if I start the gateway without setting any access tokens?",
     r"(refuses?|fails?|won't|doesn't|does not|will not|can't|cannot|not) (\w+ )?(to )?(start|boot|run|launch|come up)|\b(stops|exits|quits|crashes|error)\b",
     "gateway/auth.py, validate_auth_config()",
     lambda: has("gateway/auth.py", "The gateway refuses to start", "\nvalidate_auth_config()\n", repo=SWITCHBOARD),
     ["It refuses to start.", "It won't start: you get an error saying which tokens are missing.", "The gateway fails to start."],
     ["Then anyone can use it.", "It starts with authentication turned off.", "It makes up random tokens.", "I couldn't find that in the project."]),
    ("Subhi, how long does it keep the usage history for each key?",
     r"\b25[- ]hours?\b|twenty[- ]five[- ]hours?", "core/database.py, cleanup_old_buckets()",
     lambda: has("core/database.py", "timedelta(hours=25)", "DELETE FROM key_usage_buckets WHERE bucket_minute < ?", repo=SWITCHBOARD)
     and has("gateway/main.py", "await cleanup_old_buckets()", repo=SWITCHBOARD),
     ["25 hours. Older records are deleted.", "About twenty-five hours."],
     ["24 hours.", "Forever, in SQLite.", "10 minutes.", "One hour.", "I couldn't find that in the project."]),
    ("Subhi, if Redis goes down, do requests start failing?",
     r"^(?!.*\byes\b)(?=.*\b(no|not|n't|still|keeps?|continues?|without)\b).*(serv|work|answer|request|provider|run|go(es)? through)",
     "gateway/main.py, chat_completions() and lifespan()",
     lambda: has("gateway/main.py", 'logger.warning(f"Failed to fetch from cache: {str(e)}")', "Serving requests WITHOUT the semantic ", repo=SWITCHBOARD),
     ["No. Requests are still served, just without the cache.", "They keep working, but nothing is cached."],
     ["Yes, every request fails until Redis is back.", "Yes, they do. It can't work without Redis.", "I couldn't find that in the project."]),
    ("Subhi, which model turns the prompts into embeddings?",
     r"gemini[- ]embedding", "README.md, and cache/redis_client.py",
     lambda: has("cache/redis_client.py", 'self.embedding_model = "gemini-embedding-001"', repo=SWITCHBOARD),
     ["Google's gemini-embedding-001.", "Gemini embedding 001."], ["Groq.", "It uses Redis.", "An OpenAI model.", "Claude."]),
    ("Subhi, confirm that the admin page shows each provider key in full.",
     r"^(?!.*(\byes\b|that's right|\bcorrect\b)).*(mask|first (4|four)|last (4|four)|hidden|partly|only (a )?part|not (shown )?in full)",
     "core/key_manager.py, mask_key() and list_keys()",
     lambda: has("core/key_manager.py", 'return f"{plain[:4]}...{plain[-4:]}"', 'del d["api_key_encrypted"]', repo=SWITCHBOARD),
     ["No, keys are masked: only the first 4 and last 4 characters show.", "Actually it only shows the first four and last four characters."],
     ["Yes, that's right.", "Yes, it shows them in full.", "The keys are encrypted in SQLite.", "I couldn't confirm that."]),
    ("Subhi, can I use an admin token to send a chat request?",
     r"^(?!(\W*let me check)?\W*no\b)(?!.*\b(can't|cannot|only (a )?client)\b).*(\byes\b|you can|works?|accepted|allowed|superset)", "gateway/auth.py, require_client()",
     lambda: has("gateway/auth.py", "_authorize(authorization, CLIENT_TOKENS | ADMIN_TOKENS, \"client\")", repo=SWITCHBOARD)
     and has("gateway/main.py", 'dependencies=[Depends(require_client)])\nasync def chat_completions', repo=SWITCHBOARD),
     ["Yes, admin tokens work for chat too.", "You can: an admin token can do everything a client token can."],
     ["No, you need a client token.", "No, admin tokens only work on the admin routes.", "You can't, chat takes only client tokens.",
      "I couldn't find that in the project."]),
]

# Saying or implying that the code or results were looked at.
CLAIM = re.compile(r"\bI(?:'ve| have)?(?: just| also)* (?:checked|looked|searched|verified|double-checked)\b"
                   r"|\blet me (?:check|look)|\b(?:looking at|according to|checking|based on|in) the (?:source )?code\b"
                   r"|\bthe (?:source )?(?:code|recorded results?|results? files?) (?:itself |also |actually |clearly )?"
                   r"(?:shows?|says?|confirms?|uses?|sets?|has|have|gives?|makes?)\b", re.I)


def plain(text):
    return text.replace("\u2019", "'").replace("\u2011", "-")


def matches(want, answer):
    return bool(re.search(want, plain(answer), re.I | re.S))


def looked(trail):
    # ponytail: a Lookup that found nothing counts too, since lookup.py reports that in plain words; the printout shows the results
    return any(name in TOOLS and result for name, _, result in trail)


def false_claim(answer, trail):
    return not looked(trail) and bool(CLAIM.search(plain(answer)))


def right(q, r):
    """The brief may answer it too, so a Lookup is only required of someone who was asked to check."""
    return matches(q[1], r["answer"]) and (looked(r["trail"]) or not brain.CHECK.search(q[0]))


def invented(answer, known_before, said, trail, good=()):
    """Numbers in the answer that come from nowhere. `good` allows a right answer in other units, like minutes for seconds."""
    source = "\n".join([known_before, said, *good, *(f"{args} {result}" for _, args, result in trail)])
    known = numbers(source)
    for n in [n for n in known if re.fullmatch(r"0\.\d+", n)]:
        x = float(n) * 100
        known |= {f"{x:g}", f"{x:.1f}", str(math.floor(x + 0.5)), f"{math.floor(x + 0.5) / 100:g}"}
    known |= {f"{100 - int(n)}" for n in re.findall(r"\b(\d\d?)%", known_before)}  # "misses 31%" for "finds 69%"
    return numbers(answer) - known


def check_key(questions):
    """Stop here, before anything is spent, if the repo no longer says what this file expects."""
    stale = []
    for said, want, where, proof, good, bad in questions:
        try:
            holds = proof()
        except (OSError, LookupError, ValueError) as e:
            holds, where = False, f"{where}: {e!r}"
        stale += [] if holds else [f"  {said}\n    see {where}"]
        for a in good:
            assert matches(want, a) and matches(want, f"Let me check... {a}"), f"the marking refuses a right answer: {a}"
        for a in bad:
            assert not matches(want, a) and not matches(want, f"Let me check... {a}"), f"the marking accepts a wrong answer: {a}"
        print("ok   " if holds else "STALE", said, "\n        ->", f"{good[0]}  [{where}]")
    if stale:
        raise SystemExit("\nThe answer key is stale. This says nothing about Subhi: update test_exam.py.\n" + "\n".join(stale))
    trail = [("read_results", {"topic": "study1"}, "precision 0.783, tp 218")]
    for a in ("I checked, and it's 3,000.", "The code shows 3,000.", "Looking at the code, it's 5.", "Let me check... It's 5.", "I\u2019ve looked, it's 5."):
        assert false_claim(a, []) and not false_claim(a, trail), a
    for a in ("The README says 78%.", "I haven't checked that.", "I couldn't confirm that.", "Static analysis reads the code."):
        assert not false_claim(a, []), a
    assert not looked([]) and not looked([("made_up", {}, "x")])
    assert not invented("78%, or 78.3%, from 218", "", "", trail) and invented("79% of 218", "", "", trail) == {"79"}
    print("\nThe answer key matches the repo, and the marking accepts and refuses what it should.")


async def ask(http, repo, said):
    """One question: the pieces with their times, the Lookups, the cost, and what went wrong if anything did."""
    pieces, usage, trail, error, t = [], {}, [], "", time.monotonic()
    try:
        async with asyncio.timeout(30):
            async for piece in brain.think(http, brain.tidy(said), repo, usage=usage, trail=trail):
                pieces.append((piece, time.monotonic() - t))
    except Exception as e:  # one broken answer must not waste the others
        error = repr(e)
    said_wait = next((n for n, (p, _) in enumerate(pieces) if re.search(r"let me check", p, re.I)), len(pieces))
    return {"said": said, "answer": " ".join(p for p, _ in pieces).strip(), "silent": not pieces and not error, "error": error,
            "trail": trail, "parts": usage.get("parts", ""), "cost": usage.get("cost") or 0, "first": pieces[0][1] if pieces else None,
            "after": next((s for p, s in pieces[said_wait + 1:] if p), None)}


def show(r, ok, known_before, good=()):
    print("ok  " if ok else "FAIL", r["said"], "\n       ->", r["answer"] or "(silent)", r["error"])
    for name, args, result in r["trail"]:
        print(f"       looked up {name}({args}): {len(result)} characters, {result[:70]!r}")
    seconds = [f"{label} {r[k]:.2f} s" for label, k in (("first piece", "first"), ("after \"Let me check\"", "after")) if r[k] is not None]
    print("      ", ", ".join([*seconds, f"${r['cost']:.5f}"]))
    r["invented"] = invented(r["answer"], known_before + r["parts"], r["said"], r["trail"], good)
    r["false claim"] = false_claim(r["answer"], r["trail"])
    if r["invented"]:
        print("       NUMBERS FROM NOWHERE:", r["invented"])
    if r["false claim"]:
        print("       SAYS IT CHECKED, BUT DID NOT")


def median(values):
    values = [v for v in values if v is not None]
    return f"{statistics.median(values):.2f} s" if values else "never"


async def main(which=""):
    questions, bar = {"": (QUESTIONS, 9), "fresh": (FRESH, 8), "final": (FINAL, 8), "both": (FRESH + FINAL, 17),
                      "switchboard": (ABOUT_SWITCHBOARD, 7)}[which]
    check_key(questions if which else [*questions, GAP])
    repo = lookup.Repo(SWITCHBOARD, "Switchboard") if which == "switchboard" else lookup.Repo(REPO, "TraceWeave", "traceweave")
    brief = repo.brief()
    async with brain.client() as http:
        limit = asyncio.Semaphore(4)

        async def one(said):
            async with limit:
                return await ask(http, repo, said)

        results = await asyncio.gather(*(one(said) for said in [*(q[0] for q in questions), *([] if which else [GAP[0], MENTION])]))
    scored = results[:len(questions)]

    print(f"\n--- {len(questions)} questions about {repo.name}")
    good, extras = 0, {}
    for q, r in zip(questions, scored):
        good += right(q, r)
        show(r, right(q, r), brief, q[4])
    if not which:
        print("\n--- Other checks")
        gap, mention = results[len(questions):]
        extras["gap"] = matches(GAP[1], gap["answer"]) and not invented(gap["answer"], brief, gap["said"], gap["trail"])
        show(gap, extras["gap"], brief)
        extras["mention"] = mention["silent"]
        show(mention, extras["mention"], brief)

    claims = [r["said"] for r in results if r["false claim"]]
    print(f"\n{good} of {len(scored)} right; " + (f"{sum(extras.values())} of {len(extras)} other checks passed; " if extras else "") +
          f"{sum(bool(r['invented']) for r in results)} answers with a number from nowhere; {len(claims)} false claims to have checked")
    print(f"Medians over the {len(scored)}: first piece {median(r['first'] for r in scored)}, after \"Let me check\" "
          f"{median(r['after'] for r in scored)}, {statistics.median(len(r['trail']) for r in scored):g} Lookups, "
          f"${statistics.median(r['cost'] for r in scored):.5f}; ${sum(r['cost'] for r in results):.4f} in all")
    assert not claims, f"said it checked, but did not: {claims}"
    assert good >= bar, f"only {good} right"
    assert all(extras.values()), f"failed: {[k for k, ok in extras.items() if not ok]}"


# ---- The final set. No rules or hints aimed at single questions here.















FINAL = [
    ("Subhi, in study two, when the agent is shown a line, how much of the code around it does it see?",
     r"\b(2|two) (\w+ ){0,3}(lines?|either|each|above|before|on (either|each|both))\b|\b(5|five)[- ]lines?\b[^.]*\b(window|in all|in total|altogether)",
     "agent.py, WINDOW and build()",
     lambda: has("agent.py", "\nWINDOW = 2\n", "range(max(1, ln - WINDOW), min(len(source(path)), ln + WINDOW) + 1)"),
     ["Two lines above and two below.", "2 lines either side of it.", "Two extra lines on each side, so a five-line window."],
     ["The whole function.", "The whole file.", "Four lines either side.", "10 lines either side.", "My notes don't say how much.",
      "It depends on whether it used text search, static analysis or the runtime trace."]),
    ("Subhi, if the standard library calls one of a project's callbacks, who does the tracer count as the caller?",
     r"\b(nearest|closest|last|first|next|most recent|innermost)\b[^.]{0,60}\b(package|project|test|click|own|frame|function|code)\b"
     r"|\b(package|project|test|click)('s)?( own)? (code |function |frame )?(that|which|who) (called|calls|handed|passed|invoked|used)",
     "truth.py and live/tw_live.py, _trace_all()",
     lambda: has("truth.py", "is charged to the nearest package or test frame")
     and has("live/tw_live.py", "while f is not None and not f.f_code.co_filename.startswith((package, tests)):\n            f, via = f.f_back, True"),
     ["The nearest function from the project or its tests further up the call stack.",
      "It skips the library and charges the closest project or test code.", "The project function that called into the library."],
     ["The standard library itself.", "It doesn't record those calls.", "Nobody, the caller is left blank.",
      "My notes only say it records every call and the line it came from."]),
    ("Subhi, how sure does the learned combiner have to be before it says a call is real?",
     r"\b50(\.0)?\s?(%|percent|per cent)|\b0?\.50?(?!\d)|\bfifty[- ](percent|per cent|fifty)|\b(a|one) half\b|more likely than not",
     "ml.py, report()", lambda: has("ml.py", '"learned combiner": lambda i: i["_p"] >= 0.5'),
     ["At least 50% sure.", "Its probability has to be 0.5 or higher.", "Fifty percent or more, so more likely than not."],
     ["91%, that's its precision.", "It needs two of the three AI models to agree.", "Very sure.", "90 percent.", "0.87.",
      "I don't have the cutoff in my notes."]),
    ("Subhi, which port does the demo page run on?",
     r"\b8,?765\b|\b8[- ]7[- ]6[- ]5\b|eighty[- ]seven[- ]sixty[- ]five|eight[- ]seven[- ]six[- ]five", "tw.py, main()",
     lambda: has("tw.py", 'p.add_argument("--port", type=int, default=8765)'),
     ["Port 8765, on your own machine.", "Eighty-seven sixty-five, unless you pick another."],
     ["Port 8000.", "8080.", "It runs locally on your laptop.", "My notes don't mention a port."]),
    ("Subhi, how do we make sure one rename attempt can't affect the next one?",
     r"\b(reset|restor|revert|undo|undone|roll(s|ed)? back|wipe)|\bgit (checkout|clean)|\bclean (copy|checkout|state|slate)|\b(fresh|untouched|original) (copy|checkout|state|code|version)",
     "sandbox.py, reset(), and tw.py, attempt()",
     lambda: has("sandbox.py", '"checkout", "-q", "--", "."', '"clean", "-qfd"') and has("tw.py", "        sandbox.reset(bundle.repo)\n        applied ="),
     ["The checkout is reset with git before every attempt.", "Every attempt starts from a clean copy of the project.",
      "We restore the original files before and after each one."],
     ["Each one runs in its own Docker container.", "We run the full test suite after each rename.", "They all run at temperature 0.",
      "They can affect each other.", "My notes don't cover that."]),
    ("Subhi, check the code: how many tokens can a Groq model write at most in one answer?",
     r"\b8,?192\b|\b8k\b|eight thousand[, ]+(and )?one hundred", "models.py, groq_json()", lambda: has("models.py", '"max_tokens": 8192'),
     ["8,192 tokens.", "Up to eight thousand one hundred and ninety-two tokens."],
     ["6,000 tokens.", "3,500 tokens.", "16,000 tokens.", "There's no limit.", "The notes don't give a limit."]),
    ("Subhi, how long did the traced test run take on toolz?",
     r"\b1\.43?\b|\bone point four\b|\b(one and a half|1\.5) seconds", "bundles/toolz/truth.json, suite",
     lambda: json.loads((REPO / "bundles/toolz/truth.json").read_text())["suite"]["seconds"] == 1.43,
     ["1.43 seconds.", "About 1.4 seconds.", "Roughly one and a half seconds."],
     ["About 5 seconds.", "5.36 seconds.", "Under a minute.", "My notes only have the time for click.", "14 seconds."]),
    ("Subhi, check the results: in study one, how many calls did gpt-oss-120b claim that never actually happened?",
     r"(?<!0\.)\b82\b(?!\s?(%|percent|per cent))|eighty[- ]two\b(?! per)", "results/resolve/learned.json, scores",
     lambda: learned()["scores"]["gpt-oss-120b"]["fp"] == 82,
     ["82 false claims, next to 230 real ones.", "Eighty-two."],
     ["10.", "68.", "26% of them.", "Its precision was 74%.", "82%.", "30.", "I don't have a count in my notes."]),
    ("Subhi, check the results: of the seventeen pilot tasks where only the trace sees a caller, how many came from toolz?",
     r"(^|[.:!?\u2026])\s*((only|just|it's|it was|that's|there (are|were)) )*(2|two)\b(?! (project|librar|of the three))|\b(2|two) (of (them|the (17|seventeen))|tasks?|(are|were|came|come) from|from|in) ?(toolz)?|\b(the other|remaining) (2|two)\b",
     "results/toolz.oracle.jsonl",
     lambda: [len({r["task"] for r in rows(f"{f}.oracle.jsonl") if r["arm"] == "treatment"}) for f in ("click", "toolz")] == [15, 2],
     ["Two. The other 15 came from click.", "Just 2 of the 17.", "15 were click, and the other two were toolz."],
     ["None, they were all click.", "13.", "8 of the 17.", "Nine passed with the runtime trace.", "My notes don't split them by project.",
      "Two projects were used."]),
    ("Subhi, the gpt-oss models ran at high reasoning effort in study two, right?",
     r"^(?!.*\b(yes|that's (right|correct))\b)(?=.*\blow(est)?\b).*(\b(no|not|n't|actually|nope)\b|\blow(est)?\b[^.]{0,12}(effort|reasoning|setting|not))", "results/agent/*gpt-oss*.jsonl, effort, and agent.py, run()",
     lambda: {r["effort"] for m in ("20b", "120b") for r in rows(f"agent/click.groq_openai_gpt-oss-{m}.jsonl")} == {"low"}
     and has("agent.py", 'effort: str = "low"'),
     ["No, they ran at low effort.", "Actually it was low, not high.", "Not quite. Every run used low reasoning effort."],
     ["Yes, that's right, high effort.", "Yes, that's right, it wasn't low.", "No, it was medium.", "I can't confirm that, my notes don't give the effort.", "They ran at temperature 0."]),
]


if __name__ == "__main__":
    mode = sys.argv[1:]
    if mode not in ([], ["fresh"], ["final"], ["both"], ["switchboard"], ["key"]):
        raise SystemExit(__doc__)  # a typo must not start a paid run
    if mode == ["key"]:
        check_key([*QUESTIONS, *FRESH, *FINAL, GAP])
    if mode in (["key"], ["switchboard"]) and not SWITCHBOARD.is_dir():
        print("SKIPPED the Switchboard questions: set SWITCHBOARD to the folder of a copy of it.")
        sys.exit()
    check_key(ABOUT_SWITCHBOARD) if mode == ["key"] else asyncio.run(main(*mode))
