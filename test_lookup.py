"""Checks the Lookups against the real TraceWeave repo, offline and free.  .venv/bin/python test_lookup.py"""
import re, subprocess, sys, time

import lookup

status = lambda: subprocess.run(["git", "--no-optional-locks", "status", "--short", "--ignored"], cwd=lookup.REPO,
                                capture_output=True, text=True, check=True).stdout
before, times, opened, ran = status(), [], [], []


def audit(event, args):     # everything Python opens or runs from here on
    if event == "open" and isinstance(args[0], (str, bytes)):
        opened.append((str(args[0]), args[1]))
    elif event == "subprocess.Popen":
        ran.append(args[1])


def look(name, args):
    start = time.perf_counter()
    out = lookup.look_up(name, args)
    times.append((time.perf_counter() - start, str(name), str(args)[:40]))
    out.encode()    # a stray half-character would break the request to the model
    assert isinstance(out, str) and out.strip() and len(out) <= lookup.CAP, (name, args, out)
    return out


def has(out, *patterns):
    for p in patterns:
        assert re.search(p, out, re.I), f"no {p!r} in:\n{out}"


sys.addaudithook(audit)

# recorded results, against the headline numbers in knowledge.md
has(look("read_results", {"topic": "ground_truth"}), r"click: 1,939 tests", r"283,608 calls", r"487 of 704 \(69%\)", r"toolz: 180 tests", r"81 of 121 \(67%\)")
s1 = look("read_results", {"topic": "study1"})
has(s1, r"1,034 questions", r"\b240 are real")
whole, shared = s1.split("Only where several")[:2]
for who, p, r, f1 in [(r"static analysis \(", .94, .78, .85), ("gpt-oss-20b", .76, .91, .83), ("gpt-oss-120b", .74, .96, .83),
                      ("qwen3.8-27b", .80, .82, .81), ("learned combiner", .91, .84, .87)]:
    has(whole, rf"- {who}.*precision {p:.2f}.*recall {r:.2f}.*F1 {f1:.2f}")
    # the split by project is counted by lookup.py itself, so it must add up to the recorded total
    found = [int(n) for n in re.findall(rf"- {who}.*recall \S+ \((\d+) of", s1)]
    assert len(found) == 4 and found[0] == found[2] + found[3], (who, found)
has(shared, r"static analysis \(.*recall 0\.62", r"gpt-oss-120b.*recall 0\.90")
s2 = look("read_results", {"topic": "study2"})
has(s2, r"- text search.*22 of 27 passed, 20 lines", r"- static.*23 of 27 passed, 8 lines", r"- runtime.*25 of 27 passed, 4 lines", r"regex.*0 of 9")
for model, passes in {"gpt-oss-20b": (7, 8, 9), "gpt-oss-120b": (7, 7, 7), "qwen3.8-27b": (8, 8, 9)}.items():
    for shown, n in zip(("text search", "static", "runtime"), passes):
        has(s2, rf"- {model} with {shown}.*: {n} of 9 passed")
has(look("read_results", {"topic": "pilot"}), r"17 tasks.*\b1 of 17.*\b9 of 17.*p = 0\.008", r"123 control.*108 of 123.*108 of 123")

# code
has(look("search_code", {"text": "SYS.monitoring"}), r"truth\.py:\d+: ")
has(look("search_code", {"text": "how does cross validation group the folds"}), r"No line contains", r"ml\.py:\d+: .*\[in cross_val\]")
has(look("search_code", {"text": "def"}), r"\d+ left out")
has(look("search_code", {"text": "kubernetes"}), r"^Nothing")
for name in ("cross_val", "CROSS_VAL", "cross val", "ml.cross_val", "cross_val()"):
    has(look("read_function", {"name": name}), r"^ml\.py, lines \d+ to \d+", r"def cross_val", r"return probs")
has(look("read_function", {"name": "bundle.callers"}), r"^graph\.py.*Bundle\.callers")
for name in ("ml", "ml.py"):
    has(look("read_function", {"name": name}), r"^All of ml\.py", r"Logistic regression", r"def fit\(", r"return probs")
has(look("read_function", {"name": "server.py"}), r"^Module server\.py", r"Settings:", r"- run_live \(line")
has(look("read_function", {"name": "cross_vall"}), r"Closest: cross_val in ml\.py")
has(look("read_function", {"name": "run"}), r"^5 definitions match run", r"agent\.py, lines", r"resolve\.py, lines")
for path, text in lookup.sources().items():     # nothing in the repo breaks it
    for name, *_ in lookup.defs(path, text):
        assert "is called" not in look("read_function", {"name": f"{path}::{name}"}), (path, name)
lookup.RUN["long"] = (lambda _: "a line of text\n" * 999, "x")
has(look("long", {"x": "y"}), r"\[Cut here.* \d+ more lines not shown\.\]$")
del lookup.RUN["long"]

# hostile and malformed arguments
bad = ["../../.env", "/etc/passwd", ".env", "results/pilot/README.md", "$(touch /tmp/x)", "`id`; rm -rf ~", "--help", "-rf", "__import__('os')",
       "(" * 5000, "a" * 100_000, "\0", "\n", "", "  ", ".", "*", "[", "\\", "%s{0}", "é世\ud800", ".py", None, 7, True, 1.5, [], ["ml"], {"a": 1}, b"ml"]
for name, (_, arg) in lookup.RUN.items():
    for value in bad:
        assert "OPENROUTER" not in look(name, {arg: value}) and "The lookup failed" not in look(name, {arg: value}), (name, value)
    for args in (None, [], "ml", 3, {}, {"wrong": "ml"}, {None: 1}):
        has(look(name, args), rf'{name} needs "{arg}"')
for name in ("rm", "", None, 5, ["search_code"], {}, "look_up", "__class__"):
    has(look(name, {"text": "x"}), "no such lookup")
has(look("read_results", {"topic": "study3"}), "Choose one of: ground_truth, study1, study2, pilot")

# only the promised files were read, nothing was written, and the only command run was git's file list
repo = str(lookup.REPO) + "/"
allowed = {repo + p for p in lookup.paths()}
for path, mode in opened:
    if path.startswith(repo):
        assert mode == "r" and (path in allowed or re.fullmatch(
            r"bundles/\w+/(truth|graph)\.json|results/\w+\.oracle\.jsonl|results/agent/[^/]+\.jsonl|results/resolve/[^/]+\.jsonl?", path[len(repo):])), path
    else:
        assert mode in ("r", "rb") and ".env" not in path and "passwd" not in path, (path, mode)
assert ran == [["git", "ls-files", "-z", "*.py"]], ran
assert status() == before, "the TraceWeave repo changed"

assert [t["function"]["name"] for t in lookup.TOOLS] == list(lookup.RUN)
slowest = sorted(times, reverse=True)
assert slowest[0][0] < 0.2, slowest[0]
print(f"OK: {len(times)} lookups, median {slowest[len(times) // 2][0] * 1000:.0f} ms. Slowest: "
      + "; ".join(f"{t * 1000:.0f} ms {n} {a}" for t, n, a in slowest[:3]))
