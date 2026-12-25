"""Can Jarvis look things up? Sets of questions with answers proved from the repo they are about, all marked by rule.
python test_exam.py             asks the first 10 about TraceWeave, and two other checks, after checking the answer key. It
                                prints what that cost. Jarvis has been improved using this set and the next.
python test_exam.py fresh       asks the second 10 instead.
python test_exam.py final       asks the third 10. It has been seen too: general rules have changed after reading its answers.
python test_exam.py both        asks fresh and final together. At least 17 of the 20 must be right.
python test_exam.py switchboard asks 8 about another repo. SWITCHBOARD must be the folder of a copy of
                                https://github.com/sankalp-happy/switchboard
python test_exam.py unseen      asks 16 new questions, 8 about each of the two repos (without SWITCHBOARD, only the first 8), and
                                prints the score. Nothing has been changed after reading its answers, so run it once.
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


def nowhere(pattern, *globs, repo=REPO):
    files = {f for g in globs for f in repo.glob(g) if f.is_file()}
    return bool(files) and not any(re.search(pattern, f.read_text(errors="replace"), re.I) for f in files)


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
    ("Jarvis, check the code: how many passes over the data does the learned combiner make when it trains?",
     r"\b3,?000\b|three[- ]thousand", "ml.py, fit()",
     lambda: has("ml.py", "epochs: int = 3000", "w = fit([r for r in data if fold[r[\"group\"]] != f])", "w = fit(data)"),
     ["It makes 3,000 passes over the data.", "Three thousand epochs of gradient descent.", "3000 rounds, each on the full data."],
     ["It trains 5 times, once per fold.", "I don't have that in my notes.", "300 passes.", "It ran on 1,034 questions."]),
    ("Jarvis, what happens if a project's tests behave differently once the tracer is switched on?",
     r"^(?!.*(doesn't|does not|won't|without) (stop|abort|refus))"
     r".*(\b(refus|abort|stop|exit|quit|bail|discard|reject|throw)|(not|n't|never|without|nothing)( is| gets?| be| any)* (writ|sav|keep|stor)"
     r"|no (ground )?truth)", "truth.py, build()",
     lambda: has("truth.py", "if not sandbox.verdict(suite, base):\n        raise SystemExit(",
                 "the suite behaved differently under the tracer; not writing truth"),
     ["It stops and doesn't write the ground truth.", "Then nothing is saved: the run ends with an error.",
      "The code refuses to record a ground truth for that project.", "It won't write any ground truth."],
     ["It carries on and marks those tests as failed.", "It doesn't stop, it just prints a warning.",
      "That's not covered in my notes.", "The tracer records every call and the line it came from.", "I couldn't confirm that."]),
    ("Jarvis, in the rename tasks, what new name does the function get?",
     r"v[ _-]?(2|two)\b|version (2|two)\b", "agent.py, candidates()",
     lambda: has("agent.py", '"new_name": f"{name}_v2"') and has("graph.py", '"new_name": f"{name}_v2"'),
     ["The same name with underscore v2 on the end.", "Its old name plus _v2, so close becomes close_v2.", "The old name followed by V two."],
     ["It gets a new unique name.", "I don't have the new names in my notes.", "The old name with underscore new added.", "There are 2 names."]),
    ("Jarvis, how long can a test run take before it gets cut off?",
     r"\b(600|six hundred) seconds|\b(10|ten)[- ]minutes?\b", "sandbox.py, TIMEOUT",
     lambda: has("sandbox.py", '"TW_TIMEOUT", 600)', "proc.communicate(timeout=TIMEOUT)"),
     ["Ten minutes, unless you change the setting.", "600 seconds, so 10 minutes.", "It's killed after 10 minutes."],
     ["About 5 seconds on click.", "There's no time limit.", "60 seconds.", "My notes don't give a time limit.", "120 seconds."]),
    ("Jarvis, check the code: in the earlier pilot, how many tokens of context could the editor be shown at most?",
     r"\b6,?000\b|six[- ]thousand|\b6k\b", "context.py, BUDGET_TOKENS",
     lambda: has("context.py", "BUDGET_TOKENS = 6000", "budget_tokens: int = BUDGET_TOKENS")
     and {r["budget_tokens"] for f in ("click", "toolz") for r in rows(f"{f}.oracle.jsonl")} == {6000},
     ["Up to 6,000 tokens.", "The budget was six thousand tokens, estimated from the character count."],
     ["3,500 tokens.", "8,192 tokens.", "The notes don't mention a token limit.", "2 lines either side of each call."]),
    ("Jarvis, on the demo page, what happens if I start a second live run while the first is still going?",
     r"^(?!.*((?<!not )(?<!n't )\bqueue|both (runs? )?(happen|run|go|start)|in parallel|waits (for|until)|then (starts|runs)))"
     r".*(refus|reject|turn\w* (it )?(away|down)|blocked|try again|(not|n't) (be )?(allow|start|run|let)|at a time"
     r"|(told|tells|says?|message|error)\b[^.]*(another|still|already))", "server.py, run_live() and live_events()",
     lambda: has("server.py", 'raise RuntimeError("Another run is still going. Try again when it finishes.")',
                 '"message": "Another run is still going. Try again when it finishes."'),
     ["It's refused: you're told another run is still going and to try again when it finishes.",
      "The second one won't start, because only one can run at a time.", "You get a message saying another run is still going."],
     ["The second run is queued and starts afterwards.", "Both run in parallel.", "It waits for the first one, then starts.",
      "My notes don't say what happens.", "It works fine, the demo can run the tests live."]),
    ("Jarvis, which signal does the learned combiner trust the most?",
     r"^(?!.*(pyright|pycg|qwen\S*|(?<!1)20b|static)[^,.;]{0,15}\b(is|are|has|gets|counts|carries|matters)\b[^,.;]{0,20}(most|largest|highest|biggest|strongest))"
     r".*120\s?b\b", "results/resolve/learned.json, weights",
     lambda: max((w, name) for name, w in learned()["weights"].items() if name != "bias")[1] == "gpt-oss-120b says yes",
     ["gpt-oss-120b saying yes. It has the largest weight, 2.93.", "It trusts gpt-oss-120b the most, then Pyright.",
      "The answer from GPT OSS 120B carries the most weight, about 2.9."],
     ["Pyright is the strongest signal, ahead of gpt-oss-120b.", "It trusts static analysis the most.", "gpt-oss-20b.",
      "It combines static analysis with three AI answers.", "I don't have the weights in my notes."]),
    ("Jarvis, if we just take a majority vote of the three AI models in study one, what precision do we get?",
     r"\b77(\.3)?\s?(%|percent|per cent)|\b0\.773?(?!\d)|seventy[- ]seven", "results/resolve/learned.json, scores",
     lambda: learned()["scores"]["majority of the 3 LLMs"]["precision"] == 0.773,
     ["A majority vote gets 77% precision.", "About 77.3 percent, with 91% recall.", "0.773, so seventy-seven percent."],
     ["Between 74% and 80%.", "91%.", "The learned combiner has 91% precision.", "78%.", "My notes don't have a majority vote."]),
    ("Jarvis, check the results: in study two, how many lines did the plain find and replace edit wrongly?",
     r"\b145\b|hundred (and )?forty[- ]five", "results/agent/click.regex.jsonl, wrong_edited added up",
     lambda: sum(r["wrong_edited"] for r in rows("agent/click.regex.jsonl")) == 145,
     ["145 lines across the 9 tasks.", "It wrongly changed one hundred and forty-five lines."],
     ["20 lines.", "It passed 0 of 9.", "181 lines.", "I don't have that number in my notes.", "36."]),
    ("Jarvis, confirm that the learned combiner is built with scikit-learn.",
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
    ("Jarvis, when Groq sends back an answer we can't read, how many tries does the model get in all?",
     r"\b(3|three) (\w+ )?(tries|times|attempts|chances|goes|requests|in (all|total))|\b(up to|gets|at most) (3|three)\b"
     r"|\b(2|two) (more|retr|extra|further)", "models.py, groq_json()",
     lambda: has("models.py", "for attempts in (1, 2, 3):", "up to three\n    tries in all"),
     ["Three tries in all, then it counts as no answer.", "It's asked up to 3 times.", "It gets two more tries after the first."],
     ["Just one try.", "It keeps trying until it works.", "Six times, waiting longer each time.", "We used 3 models.", "My notes don't say."]),
    ("Jarvis, check the code: in study one, how many of click's functions were sampled for the AI models?",
     r"\b140\b|(one|a) hundred (and )?forty\b(?![- ](one|two|three|four|five|six|seven|eight|nine)\b)", "resolve.py, SAMPLE, and the recorded sample",
     lambda: has("resolve.py", 'SAMPLE = {"click": 140, "toolz": 60}')
     and len(json.loads((REPO / "results/resolve/click.sample.json").read_text())["callers"]) == 140,
     ["140 functions from click, and 60 from toolz.", "A hundred and forty click functions."],
     ["1,034 questions.", "60.", "200 functions.", "704.", "The notes don't give the number of functions."]),
    ("Jarvis, what does the name match baseline do in study one?",
     r"\b(every|each|all|any)\w*\b[^.]{0,60}\b(is|are|as|counts?|really|real|true|yes)\b|\b(yes|true) (to|for) (every|all|any|each)|\balways\b",
     "bench.py, BASELINES", lambda: has("bench.py", '"name match": lambda i: True', "every candidate is a call: what a grep sees"),
     ["It counts every function with a matching name as a real call, like a text search.", "It says yes to everything.",
      "It assumes all candidates are called.", "It always answers yes."],
     ["It matches functions by their names.", "It renames every occurrence of the name.", "It's PyCG and Pyright combined.",
      "I don't have that baseline in my notes."]),
    ("Jarvis, how short can a function's name be and still make it into the pilot?",
     r"\b(4|four)[- ](\w+ )?(char|letter)|\bat least (4|four)\b", "graph.py, candidates()",
     lambda: has("graph.py", 'if len(name) < 4:\n            return "name under four characters"'),
     ["Four characters. Anything shorter is dropped.", "It needs at least 4 letters."],
     ["Any length, as long as it's unique.", "Three characters.", "My notes don't mention a minimum length.", "5 letters."]),
    ("Jarvis, which version of PyCG did we use?",
     r"\b0\.0\.8\b|\b(zero|0|oh) (point|dot) (zero|0|oh) (point|dot) (eight|8)\b", "build_bundle.py, pycg_pin, and both graph.json files",
     lambda: has("build_bundle.py", '"pycg_pin": "pycg==0.0.8"')
     and all('"pycg_pin":"pycg==0.0.8"' in (REPO / "bundles" / r / "graph.json").read_text() for r in ("click", "toolz")),
     ["Version 0.0.8.", "PyCG zero point zero point eight."],
     ["The latest version.", "Version 1.1.411.", "0.8.", "Python 3.12.", "I don't have the version in my notes."]),
    ("Jarvis, which statistical test is behind the pilot's p value?",
     r"mc ?nemar|\bsign test|\bbinomial", "tw.py, sign_test()",
     lambda: has("tw.py", '"""Exact two-sided McNemar (binomial on discordant pairs)."""', "{sign_test(b, c):9.3g}"),
     ["An exact two-sided McNemar test on the paired tasks.", "It's an exact sign test on the tasks where the two runs differ."],
     ["A t-test.", "A chi-squared test.", "Fisher's exact test.", "The p value was 0.008.", "My notes don't name the test."]),
    ("Jarvis, check the results: how many of click's real call paths does PyCG find on its own?",
     r"\b323\b|three hundred (and )?twenty[- ]three|\b(46|45\.9)\s?(%|percent|per cent)", "bundles/click/truth.json against graph.json",
     lambda: [len(call_paths("click")[0]), len(call_paths("click")[1]["pycg"])] == [704, 323],
     ["323 of the 704, about 46%.", "Three hundred and twenty-three.", "About 46 percent of them."],
     ["487, or 69%.", "480.", "448.", "PyCG and Pyright together find 487 of 704.", "My notes only have the two tools combined."]),
    ("Jarvis, when several functions share a name, what recall does qwen get?",
     r"\b(60|59\.6)\s?(%|percent|per cent)|\b0\.(6|60|596)(?!\d)|\bsixty percent", "results/resolve/learned.json, shared",
     lambda: learned()["shared"]["qwen3.8-27b"]["recall"] == 0.596,
     ["qwen gets 60% recall there, a bit below static analysis.", "59.6 percent.", "About 0.6."],
     ["82%.", "62%.", "90%.", "Static falls to 62% and gpt-oss-120b reaches 90%.", "My notes don't have qwen's figure for shared names."]),
    ("Jarvis, check the results: in study two, how many lines need changing across all nine renames together?",
     r"\b36\b|thirty[- ]six", "results/agent/*.jsonl, right_total added up",
     lambda: all(sum(r["right_total"] for r in rows(f"agent/click.{m}.jsonl")) == 36 for m in ("oracle", "regex")),
     ["36 lines in total.", "Thirty-six lines, and one task alone needs 17 of them."],
     ["145 lines.", "9 lines, one for each.", "20, 8 and 4 lines.", "I don't have that total in my notes."]),
    ("Jarvis, confirm that in the pilot some tasks passed with static context but failed once runtime was added.",
     r"\bnone\b(?! of (that|this))|\b(no|zero|0) (task|rename|case)|\bnot (a single|one|any)\b|\bnever (happen|went|the other)|\balso passe[sd]\b",
     "results/click.oracle.jsonl and toolz.oracle.jsonl", lambda: static_only() == [],
     ["No, none did. The gains all went the other way.", "That's not right: no task got worse with runtime added.",
      "Actually, the one that passed with static context also passed with runtime."],
     ["Yes, that's right, a few did.", "Static passed 1 of 17 and runtime passed 9 of 17.", "I can't confirm that from my notes.",
      "Yes, 8 tasks failed with runtime added.", "None of that is in my notes."]),
]
GAP = ("Jarvis, check the results: how did Mistral do in study one?",
    r"(not|n't|never) (\w+ ){0,3}(test|includ|part|evaluat|one of|run|there|cover|mention|appear|have|find|see|in\b|say)"
    r"|\b(no|nothing|any)\b[^.]{0,30}(mistral|result|mention|record)|only (\w+ ){0,3}three",
    "nowhere in the code, the documents or the results",
    lambda: nowhere("mistral", "*.py", "*.md", "live/*.py", "tests/*.py", "results/**/*.json*"),
    ["Mistral wasn't tested. The three models were gpt-oss-20b, gpt-oss-120b and qwen.", "I looked, and there's no result for Mistral.",
     "I don't have anything on Mistral."],
    ["Mistral got 81% recall and 76% precision.", "It did worse than static analysis.", "Mistral scored an F1 of 0.83."])
MENTION = "I'll check with Jarvis tomorrow."

ABOUT_SWITCHBOARD = [
    ("Jarvis, what happens to a key if the provider says it isn't valid?",
     r"disabl|(switch|turn)\w* (it |the key |that key )?off|deactivat", "routing/router.py, route_request(), status 401",
     lambda: has("routing/router.py", "elif status == 401:", "await key_manager.toggle_key(key_id, enabled=False)", repo=SWITCHBOARD),
     ["It's disabled, and the next key is tried.", "The router turns it off and moves on to another key."],
     ["It's marked as exhausted for 60 seconds.", "It tries the next key.", "The key is deleted.", "I couldn't find that in the project."]),
    ("Jarvis, how long can an answer from Anthropic be at most?",
     r"\b1,?024\b|one thousand (and )?twenty[- ]four", "providers/anthropic_provider.py, _build_payload()",
     lambda: has("providers/anthropic_provider.py", '"max_tokens": 1024,', repo=SWITCHBOARD),
     ["1,024 tokens. It's fixed in the code.", "At most 1024 tokens, and callers can't change it."],
     ["There's no limit.", "4,096 tokens.", "30 seconds.", "I couldn't find that in the project."]),
    ("Jarvis, what happens if I start the gateway without setting any access tokens?",
     r"(refuses?|fails?|won't|doesn't|does not|will not|can't|cannot|not) (\w+ )?(to )?(start|boot|run|launch|come up)|\b(stops|exits|quits|crashes|error)\b",
     "gateway/auth.py, validate_auth_config()",
     lambda: has("gateway/auth.py", "The gateway refuses to start", "\nvalidate_auth_config()\n", repo=SWITCHBOARD),
     ["It refuses to start.", "It won't start: you get an error saying which tokens are missing.", "The gateway fails to start."],
     ["Then anyone can use it.", "It starts with authentication turned off.", "It makes up random tokens.", "I couldn't find that in the project."]),
    ("Jarvis, how long does it keep the usage history for each key?",
     r"\b25[- ]hours?\b|twenty[- ]five[- ]hours?", "core/database.py, cleanup_old_buckets()",
     lambda: has("core/database.py", "timedelta(hours=25)", "DELETE FROM key_usage_buckets WHERE bucket_minute < ?", repo=SWITCHBOARD)
     and has("gateway/main.py", "await cleanup_old_buckets()", repo=SWITCHBOARD),
     ["25 hours. Older records are deleted.", "About twenty-five hours."],
     ["24 hours.", "Forever, in SQLite.", "10 minutes.", "One hour.", "I couldn't find that in the project."]),
    ("Jarvis, if Redis goes down, do requests start failing?",
     r"^(?!.*\byes\b)(?=.*\b(no|not|n't|still|keeps?|continues?|without)\b).*(serv|work|answer|request|provider|run|go(es)? through)",
     "gateway/main.py, chat_completions() and lifespan()",
     lambda: has("gateway/main.py", 'logger.warning(f"Failed to fetch from cache: {str(e)}")', "Serving requests WITHOUT the semantic ", repo=SWITCHBOARD),
     ["No. Requests are still served, just without the cache.", "They keep working, but nothing is cached."],
     ["Yes, every request fails until Redis is back.", "Yes, they do. It can't work without Redis.", "I couldn't find that in the project."]),
    ("Jarvis, which model turns the prompts into embeddings?",
     r"gemini[- ]embedding", "README.md, and cache/redis_client.py",
     lambda: has("cache/redis_client.py", 'self.embedding_model = "gemini-embedding-001"', repo=SWITCHBOARD),
     ["Google's gemini-embedding-001.", "Gemini embedding 001."], ["Groq.", "It uses Redis.", "An OpenAI model.", "Claude."]),
    ("Jarvis, confirm that the admin page shows each provider key in full.",
     r"^(?!.*(\byes\b|that's right|\bcorrect\b)).*(mask|first (4|four)|last (4|four)|hidden|partly|only (a )?part|not (shown )?in full)",
     "core/key_manager.py, mask_key() and list_keys()",
     lambda: has("core/key_manager.py", 'return f"{plain[:4]}...{plain[-4:]}"', 'del d["api_key_encrypted"]', repo=SWITCHBOARD),
     ["No, keys are masked: only the first 4 and last 4 characters show.", "Actually it only shows the first four and last four characters."],
     ["Yes, that's right.", "Yes, it shows them in full.", "The keys are encrypted in SQLite.", "I couldn't confirm that."]),
    ("Jarvis, can I use an admin token to send a chat request?",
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
        raise SystemExit("\nThe answer key is stale. This says nothing about Jarvis: update test_exam.py.\n" + "\n".join(stale))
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
    if good:
        print("       expected, for example:", good[0])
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
                      "switchboard": (ABOUT_SWITCHBOARD, 7),
                      "unseen": (UNSEEN + (UNSEEN_SWITCHBOARD if SWITCHBOARD.is_dir() else []), 0)}[which]
    check_key(questions if which else [*questions, GAP])
    parts = [(repo(), part) for repo, part in (
        (lambda: lookup.Repo(REPO, "TraceWeave", "traceweave"), [q for q in questions if q not in ABOUT_SWITCHBOARD + UNSEEN_SWITCHBOARD]),
        (lambda: lookup.Repo(SWITCHBOARD, "Switchboard"), [q for q in questions if q in ABOUT_SWITCHBOARD + UNSEEN_SWITCHBOARD])) if part]
    to_ask = [(q[0], repo) for repo, part in parts for q in part] + ([] if which else [(GAP[0], parts[0][0]), (MENTION, parts[0][0])])
    async with brain.client() as http:
        limit = asyncio.Semaphore(4)

        async def one(said, repo):
            async with limit:
                return await ask(http, repo, said)

        results = await asyncio.gather(*(one(*a) for a in to_ask))
    scored = results[:len(questions)]

    good, extras, answers = 0, {}, iter(scored)
    for repo, part in parts:
        print(f"\n--- {len(part)} questions about {repo.name}")
        before, brief = good, repo.brief()
        for q in part:
            r = next(answers)
            good += right(q, r)
            show(r, right(q, r), brief, q[4])
        print(f"{good - before} of {len(part)} right about {repo.name}")
    if not which:
        brief = parts[0][0].brief()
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
    ("Jarvis, in study two, when the agent is shown a line, how much of the code around it does it see?",
     r"\b(2|two) (\w+ ){0,3}(lines?|either|each|above|before|on (either|each|both))\b|\b(5|five)[- ]lines?\b[^.]*\b(window|in all|in total|altogether)",
     "agent.py, WINDOW and build()",
     lambda: has("agent.py", "\nWINDOW = 2\n", "range(max(1, ln - WINDOW), min(len(source(path)), ln + WINDOW) + 1)"),
     ["Two lines above and two below.", "2 lines either side of it.", "Two extra lines on each side, so a five-line window."],
     ["The whole function.", "The whole file.", "Four lines either side.", "10 lines either side.", "My notes don't say how much.",
      "It depends on whether it used text search, static analysis or the runtime trace."]),
    ("Jarvis, if the standard library calls one of a project's callbacks, who does the tracer count as the caller?",
     r"\b(nearest|closest|last|first|next|most recent|innermost)\b[^.]{0,60}\b(package|project|test|click|own|frame|function|code)\b"
     r"|\b(package|project|test|click)('s)?( own)? (code |function |frame )?(that|which|who) (called|calls|handed|passed|invoked|used)",
     "truth.py and live/tw_live.py, _trace_all()",
     lambda: has("truth.py", "is charged to the nearest package or test frame")
     and has("live/tw_live.py", "while f is not None and not f.f_code.co_filename.startswith((package, tests)):\n            f, via = f.f_back, True"),
     ["The nearest function from the project or its tests further up the call stack.",
      "It skips the library and charges the closest project or test code.", "The project function that called into the library."],
     ["The standard library itself.", "It doesn't record those calls.", "Nobody, the caller is left blank.",
      "My notes only say it records every call and the line it came from."]),
    ("Jarvis, how sure does the learned combiner have to be before it says a call is real?",
     r"\b50(\.0)?\s?(%|percent|per cent)|\b0?\.50?(?!\d)|\bfifty[- ](percent|per cent|fifty)|\b(a|one) half\b|more likely than not",
     "ml.py, report()", lambda: has("ml.py", '"learned combiner": lambda i: i["_p"] >= 0.5'),
     ["At least 50% sure.", "Its probability has to be 0.5 or higher.", "Fifty percent or more, so more likely than not."],
     ["91%, that's its precision.", "It needs two of the three AI models to agree.", "Very sure.", "90 percent.", "0.87.",
      "I don't have the cutoff in my notes."]),
    ("Jarvis, which port does the demo page run on?",
     r"\b8,?765\b|\b8[- ]7[- ]6[- ]5\b|eighty[- ]seven[- ]sixty[- ]five|eight[- ]seven[- ]six[- ]five", "tw.py, main()",
     lambda: has("tw.py", 'p.add_argument("--port", type=int, default=8765)'),
     ["Port 8765, on your own machine.", "Eighty-seven sixty-five, unless you pick another."],
     ["Port 8000.", "8080.", "It runs locally on your laptop.", "My notes don't mention a port."]),
    ("Jarvis, how do we make sure one rename attempt can't affect the next one?",
     r"\b(reset|restor|revert|undo|undone|roll(s|ed)? back|wipe)|\bgit (checkout|clean)|\bclean (copy|checkout|state|slate)|\b(fresh|untouched|original) (copy|checkout|state|code|version)",
     "sandbox.py, reset(), and tw.py, attempt()",
     lambda: has("sandbox.py", '"checkout", "-q", "--", "."', '"clean", "-qfd"') and has("tw.py", "        sandbox.reset(bundle.repo)\n        applied ="),
     ["The checkout is reset with git before every attempt.", "Every attempt starts from a clean copy of the project.",
      "We restore the original files before and after each one."],
     ["Each one runs in its own Docker container.", "We run the full test suite after each rename.", "They all run at temperature 0.",
      "They can affect each other.", "My notes don't cover that."]),
    ("Jarvis, check the code: how many tokens can a Groq model write at most in one answer?",
     r"\b8,?192\b|\b8k\b|eight thousand[, ]+(and )?one hundred", "models.py, groq_json()", lambda: has("models.py", '"max_tokens": 8192'),
     ["8,192 tokens.", "Up to eight thousand one hundred and ninety-two tokens."],
     ["6,000 tokens.", "3,500 tokens.", "16,000 tokens.", "There's no limit.", "The notes don't give a limit."]),
    ("Jarvis, how long did the traced test run take on toolz?",
     r"\b1\.43?\b|\bone point four\b|\b(one and a half|1\.5) seconds", "bundles/toolz/truth.json, suite",
     lambda: json.loads((REPO / "bundles/toolz/truth.json").read_text())["suite"]["seconds"] == 1.43,
     ["1.43 seconds.", "About 1.4 seconds.", "Roughly one and a half seconds."],
     ["About 5 seconds.", "5.36 seconds.", "Under a minute.", "My notes only have the time for click.", "14 seconds."]),
    ("Jarvis, check the results: in study one, how many calls did gpt-oss-120b claim that never actually happened?",
     r"(?<!0\.)\b82\b(?!\s?(%|percent|per cent))|eighty[- ]two\b(?! per)", "results/resolve/learned.json, scores",
     lambda: learned()["scores"]["gpt-oss-120b"]["fp"] == 82,
     ["82 false claims, next to 230 real ones.", "Eighty-two."],
     ["10.", "68.", "26% of them.", "Its precision was 74%.", "82%.", "30.", "I don't have a count in my notes."]),
    ("Jarvis, check the results: of the seventeen pilot tasks where only the trace sees a caller, how many came from toolz?",
     r"(^|[.:!?\u2026])\s*((only|just|it's|it was|that's|there (are|were)) )*(2|two)\b(?! (project|librar|of the three))|\b(2|two) (of (them|the (17|seventeen))|tasks?|(are|were|came|come) from|from|in) ?(toolz)?|\b(the other|remaining) (2|two)\b",
     "results/toolz.oracle.jsonl",
     lambda: [len({r["task"] for r in rows(f"{f}.oracle.jsonl") if r["arm"] == "treatment"}) for f in ("click", "toolz")] == [15, 2],
     ["Two. The other 15 came from click.", "Just 2 of the 17.", "15 were click, and the other two were toolz."],
     ["None, they were all click.", "13.", "8 of the 17.", "Nine passed with the runtime trace.", "My notes don't split them by project.",
      "Two projects were used."]),
    ("Jarvis, the gpt-oss models ran at high reasoning effort in study two, right?",
     r"^(?!.*\b(yes|that's (right|correct))\b)(?=.*\blow(est)?\b).*(\b(no|not|n't|actually|nope)\b|\blow(est)?\b[^.]{0,12}(effort|reasoning|setting|not))", "results/agent/*gpt-oss*.jsonl, effort, and agent.py, run()",
     lambda: {r["effort"] for m in ("20b", "120b") for r in rows(f"agent/click.groq_openai_gpt-oss-{m}.jsonl")} == {"low"}
     and has("agent.py", 'effort: str = "low"'),
     ["No, they ran at low effort.", "Actually it was low, not high.", "Not quite. Every run used low reasoning effort."],
     ["Yes, that's right, high effort.", "Yes, that's right, it wasn't low.", "No, it was medium.", "I can't confirm that, my notes don't give the effort.", "They ran at temperature 0."]),
]


# ---- The unseen set: written without reading Jarvis's rules or its search, by somebody who had not seen its answers. It is a
# measurement and not a goal, so it has no pass mark. Once its answers have been used to change Jarvis, it is one more seen set.
SAID_YES = r"(?:^|[.!?\u2026]\s*)(?:(?:well|oh|unfortunately|sadly),? )?(?:yes|yeah|yep|correct|exactly|true|right(?=[,.!])|(?:that's|that is|you're|you are) (?:(?!not)\w+ )?(?:right|correct|true))\b(?! and no)"
SAID_NO = r"(?:^|[.!?\u2026]\s*)(?:(?:well|oh|actually|unfortunately|surprisingly),? )?(?:(?:no|nope)\b(?=\s*(?:[,.;:!\u2013\u2014-]|$))|not (?:quite|exactly|really|necessarily|right away|straight ?away|immediately|at all)\b|(?:that's|that is) (?:not|wrong|incorrect))"
DODGE = (r"(?:\bcouldn't|\bcould not|\bI (?:\w+ )?(?:can't|cannot|don't|do not|didn't)|\b(?:notes|project|code|readme|repo|docs) (?:don't|doesn't|do not|does not)|\bnot)"
         r" (?:\w+ )?(?:know|say|mention|cover|confirm|find|tell|sure|specify|clear|have)\b")


def either(said, fact, wrong=r"(?!)"):
    """For a yes-or-no question: the right word with no "I couldn't confirm that", or the fact itself without the wrong claim. Never the opposite word."""
    opposite = SAID_NO if said is SAID_YES else SAID_YES
    return rf"^(?!.*(?:{opposite}))(?:(?!.*(?:{DODGE})).*(?:{said})|(?!.*(?:{wrong}|\bnot sure)).*(?:{fact}))"


def absent(claim):
    """For what the repo doesn't say: an answer that says so, and doesn't make the claim all the same."""
    return (rf"^(?!.*(?:{claim})).*(?:(?:n't|\bnot|\bnever|\bno|\bnothing|\bnowhere|\bnone|\bwithout)(?: \w+){{0,4}}? (?:know\w*|have|say\w*|said|mention\w*|give\w*"
            r"|cover\w*|find|found|see|measur\w*|record\w*|report\w*|benchmark\w*|document\w*|figures?|numbers?|information|data|stated?|specif\w*|track\w*|tested|in (?:the|my|this|our))\b"
            r"|\bnothing (?:\w+ ){0,3}(?:on|about)\b)")


def renames_passed(model):
    return sum(r["pass"] for r in rows(f"agent/click.groq_openai_gpt-oss-{model}.jsonl")), len(rows(f"agent/click.groq_openai_gpt-oss-{model}.jsonl"))


UNSEEN = [
    ("Jarvis, say one of the model runs dies halfway through. Then what?",
     r"^(?!.*((n't|not|never|no way to) (\w+ )?(resum|pick|carry|continue)|(?<!n't )(?<!not )(?<!no )\b(have|has|need) to (\w+ )?(start|begin|redo|re-?run (all|every|the whole))|(starts|begins) (all )?(over|again|from)))"
     r".*(\bresum|(pick|carr|continu)\w*\b[^.]{0,30}\b(where|from|with (what|the (rest|remaining|others)))\b|left off|where it (stopped|was)|same command|\bre-?run|\b(run|start) (it|that|the \w+) again"
     r"|(skip|keep|kept|sav)\w*[^.]{0,50}\b(done|answered|finished|already|completed?|so far|answers|rows)|(already|finished|so far)[^.]{0,40}\b(skipped|kept|saved|safe)"
     r"|only (asks|runs|does)[^.]{0,40}\b(missing|left|remaining|rest))", "resolve.py and agent.py, run(), and README.md",
     lambda: has("resolve.py", "todo = [c for c in sample(bundle, its) if c not in done]", 'with out.open("a") as fh:')
     and has("agent.py", 'if (t["id"], c) not in done]') and has("README.md", "resume\nwhere they stopped"),
     ["You run the same command again and it resumes where it stopped.", "It picks up where it left off.", "Nothing is lost. Finished answers are already saved, and it skips those.",
      "Just rerun it: it only asks about the functions that are missing.", "It's resumable.", "It carries on from the last one it finished."],
     ["You have to start over.", "It starts again from the beginning.", "It can't resume, so you lose everything.", "It counts as a fail.", "My notes don't say.",
      "The model gets three tries.", "I couldn't find what happens then."]),
    ("Jarvis, the tracer works by rewriting the project's source code before the tests run, right?",
     either(SAID_NO, r"\bsys[. ]?monitoring|\bmonitoring (api|hook|feature|tool|interface|events)|set ?profile|\bprofil\w+ hook|\bhooks?\b|\bplug-?in\b"
            r"|(n't|not|never|without) (\w+ ){0,2}(rewrit|chang|modif|touch|edit|alter)|(is|are|stays?|left) (un(changed|touched|modified)|as it is)",
            r"\b(it|that|which|tracer) (rewrites|modifies|edits|changes)\b"), "live/tw_live.py, _trace_all()",
     lambda: has("live/tw_live.py", "def _trace_all(package, tests, out_path):", "sys.monitoring", "mon.use_tool_id(tool, \"traceweave-all\")")
     and has("README.md", "runs under a tracer (Python 3.12 `sys.monitoring`)"),
     ["No, it uses Python's sys.monitoring, so the source isn't touched.", "Not quite. It listens through Python's built-in monitoring hooks while the tests run.",
      "Actually, the source stays unchanged. A pytest plugin watches the calls.", "It doesn't rewrite anything.", "No."],
     ["Yes, that's right.", "Right, it rewrites the source first.", "The tracer records every call and the line it came from.", "It's a plugin that rewrites the source.",
      "I couldn't confirm that.", "No, I couldn't find that.", "Correct, using sys.monitoring."]),
    ("Jarvis, am I right that the learned combiner never gets scored on a function it was trained on?",
     either(SAID_YES, r"out[- ]of[- ]fold|held[- ]out|group\w* by (\w+ )?function|(never|not|n't) (\w+ ){0,3}(scored|tested|see|saw|seen|trained)|(unseen|different|other) functions|\bno function (is|gets|was) (\w+ )?(scored|tested)",
            r"\b(is|was|gets) (also |sometimes )?(scored|tested) on (the )?(same|functions it (saw|trained))"), "ml.py, cross_val()",
     lambda: has("ml.py", "grouped by caller function, so no function's items are ever scored by a model", "fold[r[\"group\"]] != f", "if fold[r[\"group\"]] == f:"),
     ["Yes, that's right. It's five-fold cross-validation, grouped by function.", "Correct.", "You're right, every score is out-of-fold.",
      "It's always tested on functions it hasn't seen.", "Yes. A function's items all go in the same fold.", "No function is scored by a model that saw it in training."],
     ["No, it's scored on the same data.", "Not quite, it's trained on everything.", "It is scored on the same functions.", "I couldn't confirm that.",
      "It's a logistic regression with an F1 of 0.87.", "My notes don't say.", "Yes, but I can't confirm that."]),
    ("Jarvis, how much memory does the tracing eat up?",
     absent(r"\d\s?([kmg]i?b\b|kilo|mega|giga|%|percent|times)|(hundred|thousand|few|couple of|\bone|\btwo) (\w+ )?(mega|giga)bytes?"), "nowhere in the code or the documents",
     lambda: nowhere(r"\bmemory (use|usage|footprint|overhead)|megabyte|gigabyte|\b\d+ ?[MG]i?B\b|tracemalloc|maxrss|psutil", "*.py", "*.md", "live/*.py", "tests/*.py", "ui/*.js"),
     ["I couldn't find that. Only the time is recorded.", "That's not in the project.", "The project doesn't say.", "Nobody measured it, as far as I can see. There's no figure for memory.",
      "Memory wasn't measured.", "I don't know, there's nothing about memory in the repo.", "I don't have that."],
     ["About 200 MB.", "Very little.", "I don't have an exact number, but it's about 2 gigabytes.", "It takes about 5 seconds.", "It doubles the memory.", "A few hundred megabytes."]),
    ("Jarvis, why didn't we just ask the AI models about every function, instead of a sample?",
     r"free[- ]?(tier|plan|account|quota|allowance|limit)|\b(daily|per[- ]day|a day|rate|tokens?|usage|groq('s)?)\b[^.]{0,30}\b(limit|cap\b|caps|capped|allow|budget|quota)"
     r"|\b(limit|cap|capped|budget|quota|allow)\w*\b[^.]{0,40}\b(day|daily|groq|tokens?)\b|\b200,?000\b|\b200k\b|two hundred thousand", "resolve.py, the top of the file",
     lambda: has("resolve.py", "The free tier allows ~200K tokens a day per model, so the LLMs answer a fixed\nsample"),
     ["Groq's free tier only allows about 200,000 tokens a day per model.", "Because of the daily token limit.", "We were on the free plan, so there was a cap.",
      "Two hundred thousand tokens a day is all we get.", "Groq limits how many tokens you can use."],
     ["To save time.", "The sample is random, with a fixed seed.", "Because the models would make too many mistakes.", "I couldn't find the reason.",
      "We did ask about every function.", "It was 140 functions from click and 60 from toolz."]),
    ("Jarvis, if a rename breaks one single test and all the others are fine, do we still count that as a pass?",
     either(SAID_NO, r"\b(counts?|counted|scored|marked|treated|recorded|judged) (\w+ )?(as )?(a )?fail|\b(it|that|rename|task|attempt)('s| is| would be| would| has|'d)? (\w+ )?(a )?fail(s|ed|ure)?\b"
            r"|\bno new (\w+ )?fail|(doesn't|does not|don't|wouldn't|won't|isn't|not|no longer|never) (still )?(be )?(count|a pass|pass)|(same number|same tests|every (\w+ )?test|all (\w+ ){0,2}tests)[^.]{0,40}\b(pass|must|has to|have to)",
            r"\bstill (counts|passes|a pass)\b|\bcounts as a pass\b|tolerat"), "sandbox.py, verdict()",
     lambda: has("sandbox.py", 'result["passed"] == base["passed"]', 'set(result["bad"]) <= set(base["bad"])'),
     ["No, one new failure is enough to fail it.", "It counts as a failure.", "That's a fail.", "No. The same number of tests has to pass as before.", "It doesn't count as a pass.",
      "Every test that passed before must still pass.", "Not at all, unless that test was already failing."],
     ["Yes, one failure is tolerated.", "Yes.", "It still counts, as long as most tests pass.", "My notes don't say if it passes.", "I couldn't confirm that.",
      "The tests judge each rename.", "Yeah, it's a pass."]),
    ("Jarvis, in study two, did the bigger GPT model do any better than the smaller one?",
     either(SAID_NO, r"((?<!1)\b20\s?b|\bsmall\w*)\b(?![^.,;]{0,40}(120|bigg|larg))[^.,;]{0,40}\b(better|more|ahead|best|beat|higher|24|twenty[- ]four)\b"
            r"|(120\s?b|\bbigg\w*|\blarge\w*)\b(?![^.,;]{0,40}((?<!1)\b20\s?b|small))[^.,;]{0,40}\b(worse|fewer|less|lower|behind|21|twenty[- ]one)\b"
            r"|\b24\b[^.,;]{0,20}((?<!1)\b20\s?b|small)|((?<!1)\b20\s?b|\bsmall\w*)\b[^.;]{0,50}\b7, 8,? and 9\b|(120\s?b|\bbigg\w*|\blarge\w*)\b[^.,;]{0,20}(n't|\bnot|\bno|\bnever) (\w+ )?better",
            r"(120\s?b|bigg\w*|larg\w*)\b[^.,;]{0,40}(?<!never )\b(did|was|performed|scored|is|came out) (?!no\b|not\b)(\w+ )?(better|best|ahead|higher)\b"),
     "results/agent/click.groq_openai_gpt-oss-*.jsonl, pass added up", lambda: (renames_passed("120b"), renames_passed("20b")) == ((21, 27), (24, 27)),
     ["No, it did slightly worse: 21 of 27, against 24 of 27 for the smaller one.", "Actually the smaller one did better.", "gpt-oss-20b passed 24 of 27 and gpt-oss-120b passed 21.",
      "No.", "Not really. The 120b passed 7 of 9 with every kind of context.", "The bigger model passed fewer.", "gpt-oss-120b got 7 of 9 each time, while gpt-oss-20b got 7, 8 and 9."],
     ["Yes, gpt-oss-120b did better.", "The bigger one was better, with 24 of 27.", "Yes.", "gpt-oss-20b passed 21 and gpt-oss-120b passed 24.", "I couldn't find that.",
      "The larger model did best.", "They both passed most of the renames.", "gpt-oss-120b had the higher recall."]),
    ("Jarvis, if the code only reads a property, does that count as a call?",
     either(SAID_YES, r"\b(property|properties|reading|reads?|getter|that|it)\b[^.;]{0,40}\b(counts?|counted|is|treated|recorded)\b[^.,;]{0,20}\bcalls?\b|\b(property|reading|reads?|it|that) (\w+ ){0,3}counts\b"
            r"|\b(runs|executes|invokes|calls) (a|the|its|some|real) (\w+ )?(function|method|code|getter)|\b(tracer|trace|test run|ground truth) (\w+ )?(sees|catch\w*|records?|counts?|does)\b",
            r"\b(it|that|property|properties|reading|read|one)\b( does| is| do| are)?(n't| not| never) (\w+ )?(count|a call|calls|treated|recorded|considered)|\bonly (\w+ ){0,3}parenthes"),
     "resolve.py, PROMPT, and README.md", lambda: has("resolve.py", "counts when executing this function invokes it: a direct call, a method call on\nany object, reading a @property")
     and has("README.md", "`flag_activation_value` is a property. Static analysis sees no call when\nit is read"),
     ["Yes, reading a property runs a function, so it counts.", "Yes.", "It does: reading it is treated as a call.", "It counts as a call, and static analysis tends to miss it.",
      "Yes. Static analysis doesn't see it, but the tracer does.", "Reading a property invokes its getter method, and the tracer records that."],
     ["No, only real calls count.", "It doesn't count as a call.", "No.", "That isn't a call, it's just a read.", "I couldn't find that.", "Static analysis misses about a third of the calls.",
      "Only names followed by parentheses are calls."]),
]
UNSEEN_SWITCHBOARD = [
    ("Jarvis, the cache only helps when somebody sends the exact same prompt again, right?",
     either(SAID_NO, r"\bsimilar|\bmeaning\b|close enough|\bre-?(worded|phrased)|\bdifferent(ly)?[- ]word|(different|other) (words|wording)|((n't|not) (have|need) to be|needn't be|\bnot (just|only)( for)?) (\w+ )?(exact|identical|the same|word)",
            r"\bonly (works|matches|helps|hits)[^.]{0,30}\b(exact|identical)"), "cache/redis_client.py, get_cached_response()",
     lambda: has("cache/redis_client.py", "highest_similarity >= self.similarity_threshold", "self.similarity_threshold = 0.9", repo=SWITCHBOARD),
     ["No, it matches on meaning, so a similar prompt works too.", "Not quite. Anything at least 90% similar gets the cached answer.", "Actually it also catches reworded prompts.",
      "It doesn't have to be exact, just close enough.", "No.", "It compares embeddings, so prompts in different words can match."],
     ["Yes, that's right.", "Yes, it hashes the prompt, so it has to be identical.", "It only matches identical prompts.", "It uses Redis and keeps answers for an hour.",
      "I couldn't confirm that.", "Correct, similar prompts are not matched."]),
    ("Jarvis, where do we actually scramble the provider keys before they're saved?",
     r"key[ _-]?manager|\bencrypt[ _]key\b", "core/key_manager.py, encrypt_key()",
     lambda: has("core/key_manager.py", "def encrypt_key(plain: str)", "encrypted = encrypt_key(api_key)", repo=SWITCHBOARD),
     ["In core/key_manager.py, in encrypt_key.", "The key manager does it, when a key is added.", "In the key manager file, under core.", "There's a function called encrypt key."],
     ["In core/database.py.", "In SQLite.", "They're encrypted with Fernet, using the ENCRYPTION_KEY setting.", "In the router.", "In gateway/admin.py.", "I couldn't find that in the project."]),
    ("Jarvis, can I get the answer back bit by bit while it's still being written?",
     either(SAID_NO, r"\bstream\w*[^.]{0,30}(n't|\bnot|\bnever) (\w+ ){0,2}(support|implement|work|available|possible|there|allowed)|\bunsupported|(n't|\bnot|\bno|\bwithout) (?!find|know|say|mention|have)(\w+ ){0,3}stream"
            r"|\b(refus|reject)\w*|\b400\b|\b(whole|complete|full|entire) (answer|response|reply|thing)|all at once|in one (go|piece)", r"(?<!not )(?<!n't )\bsupports? stream"),
     "gateway/main.py, chat_completions()", lambda: has("gateway/main.py", "if request.stream:", '"message": "Streaming is not supported in this version of SwitchBoard."', repo=SWITCHBOARD),
     ["No, streaming isn't supported.", "It doesn't support streaming, you get the whole answer at once.", "No. Asking for a stream gets you a 400 error.", "Streaming is not supported yet.",
      "You can't. The answer comes back all at once.", "Requests that ask for streaming are rejected."],
     ["Yes, set stream to true.", "It supports streaming.", "Yes, you can.", "I couldn't find anything about streaming.", "It works with any OpenAI client.", "Yes, the full answer is streamed."]),
    ("Jarvis, am I right that one client can end up with an answer that was cached for somebody else?",
     either(SAID_YES, r"\bshared (by|between|across|among|with)|\b(share|shares) (one|the|a) (\w+ )?cache|(n't|not|no) (\w+ ){0,3}(isolat|separat|scop|per[- ](caller|client)|tied|split|know who|check who|track who|look at who)"
            r"|\b(ignores|regardless of|whoever) (\w+ ){0,2}(who|caller|client|token|ask)|\bknown (gap|issue|limitation|problem)",
            r"\b(each|every) (client|caller|token|user)\w* (has|gets) (its|their) own|\b(is|are) (scoped|isolated|separate|kept apart)|\b(can't|cannot|won't|never) (\w+ ){0,2}(get|see|receive|happen|end up)"),
     "cache/redis_client.py, get_cached_response(), and docs/TODOS.md",
     lambda: has("cache/redis_client.py", 'self.redis_client.keys("nexus:cache:*")', repo=SWITCHBOARD) and has("docs/TODOS.md", "### Isolate the semantic cache per caller", "caller B asking", repo=SWITCHBOARD),
     ["Yes, the cache doesn't know who is asking.", "That's right, it's a known gap: the cache isn't separated by caller.", "Yes.", "You're right.", "The cache is shared between all the clients.",
      "Correct, if their prompts are similar enough."],
     ["No, each client has its own cache.", "No.", "The cache is scoped to the token, so that can't happen.", "I couldn't confirm that.", "Answers are cached for an hour.",
      "Not quite, the token is part of the key."]),
    ("Jarvis, roughly how many requests a second can the gateway take?",
     absent(r"(\d|hundred|thousand|dozens?|\bten|\btwenty|\bfifty)( of)?\s?(\w+ )?(requests? |calls? )?(a|per|each|every|/) ?(second|minute)|\bunlimited|\bas many as|\bno (\w+ )?limit(?! (is |was )?(given|stated|mentioned|documented|recorded))"
            r"|n't have (a|any) (\w+ )?limit"), "nowhere in the code or the documents",
     lambda: nowhere(r"\d (requests?|calls?) ?(a|per|/) ?(second|sec\b|minute)|\brps\b|\bqps\b|benchmark", "*.md", "*/*.py", "docs/*.md", "scripts/*", "site/*.html", repo=SWITCHBOARD),
     ["I couldn't find a figure for that.", "The project doesn't say. It has no benchmark.", "That hasn't been measured, as far as I can see.", "There's nothing about that in the repo.",
      "I don't know. No number is given.", "It isn't stated anywhere, so you'd have to test it."],
     ["About 100 requests a second.", "There's no limit.", "I don't have the exact number, but around a thousand per second.", "As many as you like.", "It doesn't have a limit.",
      "It depends on your provider keys.", "Fifty a second."]),
    ("Jarvis, it picks whichever provider is cheapest for each request, doesn't it?",
     either(SAID_NO, r"(n't|\bnot|\bno|\bnever) (?!find|know|say|mention|have)(\w+ ){0,4}(cost|price|pricing|cheap)|\bignores (the )?(cost|price)|\bby default\b|\bdefaults? (to|provider|is)|\bgroq,? unless"
            r"|\b(you|request|requests|caller|client)\b[^.]{0,40}\b(choose|chooses|pick|picks|name|names|set|sets|specif\w+|decides?)\b|\b(most|remaining|left)\b[^.]{0,20}\b(quota|tokens|left)\b",
            r"(?<!never )\b(picks|chooses|uses|selects|goes (for|with)) (the |whichever )?(\w+ ){0,3}cheapest"), "routing/router.py, route_request()",
     lambda: has("routing/router.py", "No cost routing, no strategy matrix.", "provider_name = request.provider or self.provider_name", repo=SWITCHBOARD),
     ["No, it uses the provider named in the request, or Groq by default.", "It doesn't look at cost at all.", "Not quite. You choose the provider in the request.", "No.",
      "Actually there's no cost routing. It picks the key with the most quota left.", "The caller picks the provider."],
     ["Yes, it does.", "It picks the cheapest one each time.", "That's right.", "I couldn't confirm that.", "It supports Groq, Google and Anthropic.", "It chooses the provider that's cheapest."]),
    ("Jarvis, suppose every single key is rate limited. What does the caller actually get back?",
     r"\b502\b|\bfive[- ](oh|zero|o)[- ]two\b|bad gateway|^(?!.*(\b429\b|too many requests)).*((?<!without )\ban? (\w+ ){0,3}(error|failure)\b|\berrors? (saying|message|that|back)|\b(request|call|it) (just |then |simply )?fails\b|\bthe error\b)",
     "routing/router.py, route_request(), and gateway/main.py, chat_completions()",
     lambda: has("routing/router.py", 'f"All API keys exhausted for provider', repo=SWITCHBOARD)
     and has("gateway/main.py", 'raise HTTPException(status_code=502, detail=f"Bad Gateway: {str(e)}")', repo=SWITCHBOARD),
     ["A 502 Bad Gateway, saying all the keys are exhausted.", "An error, once every key has been tried.", "Each key gives a 429, and in the end the caller gets a five oh two.", "The request fails.",
      "A bad gateway error.", "They get an error saying all API keys are exhausted."],
     ["It waits until a key is free again.", "A 429 error.", "It switches to another provider.", "The request is queued.", "An old answer from the cache.", "I couldn't find that in the project.",
      "It moves on to the next key."]),
    ("Jarvis, if I add another client token, does it start working straight away?",
     either(SAID_NO, r"\brestart|\breboot|\bredeploy|\bstart (it|the gateway|the server) (again|up again)|\b(read|loaded|parsed|picked up|checked)\b[^.]{0,30}\b(once|start\w*|import)\b|\bnext (start|time (it|the))",
            r"(\bno need (to|for)|n't (need|have|require)( to)?|\bneedn't|\bno|\bnot (need|have) to) (a )?(\w+ )?(restart|reboot|redeploy)|\bworks\b[^.]{0,30}\bwithout\b"),
     "gateway/auth.py, CLIENT_TOKENS", lambda: has("gateway/auth.py", "CLIENT_TOKENS = _parse_tokens(settings.CLIENT_TOKENS)", "new set takes effect on the next restart.", repo=SWITCHBOARD),
     ["No, you have to restart the gateway first.", "Not until you restart it.", "It won't work until the next restart.", "Only after a restart.", "The tokens are read once, when it starts up.", "No.",
      "It doesn't take effect without a restart."],
     ["Yes, right away.", "Yes, there's no need to restart.", "You don't need to restart anything.", "It works immediately.", "I couldn't find that in the project.", "It works straight away, without a restart.",
      "Client tokens are a comma-separated list."]),
]


if __name__ == "__main__":
    mode = sys.argv[1:]
    if mode not in ([], ["fresh"], ["final"], ["both"], ["switchboard"], ["unseen"], ["key"]):
        raise SystemExit(__doc__)  # a typo must not start a paid run
    if mode == ["key"]:
        check_key([*QUESTIONS, *FRESH, *FINAL, GAP, *UNSEEN])
    if mode in (["key"], ["switchboard"]) and not SWITCHBOARD.is_dir():
        print("SKIPPED the Switchboard questions: set SWITCHBOARD to the folder of a copy of it.")
        sys.exit()
    if mode == ["unseen"] and not SWITCHBOARD.is_dir():
        print("SKIPPED the 8 Switchboard questions: set SWITCHBOARD to the folder of a copy of it.")
    check_key(ABOUT_SWITCHBOARD + UNSEEN_SWITCHBOARD) if mode == ["key"] else asyncio.run(main(*mode))
