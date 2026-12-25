"""What TraceWeave needs beyond reading its files: the recorded numbers of its studies, worked out from its results."""
import fnmatch, json, math, re
from collections import defaultdict
from functools import partial

from lookup import RESULTS_FIRST, tool

STATIC = "PyCG ∪ Pyright"
WHO = {STATIC: "static analysis (PyCG and Pyright)", "majority of the 3 LLMs": "majority vote of the 3 AI models",
       "static ∪ any LLM": "static analysis or any AI model says yes"}


def load(repo, path):
    text = repo.raw(path, 20_000_000).decode()      # refuses links and anything outside the repo
    return [json.loads(l) for l in text.splitlines()] if path.endswith("l") else json.loads(text)


def score(who, tp, fp, fn):
    return (f"- {WHO.get(who, who)}: precision {tp / (tp + fp):.2f} ({tp} of {tp + fp}), recall {tp / (tp + fn):.2f} "
            f"({tp} of {tp + fn}), F1 {2 * tp / (2 * tp + fp + fn):.2f}")


def edges(repo, project):
    """What the test run recorded, calls made by tests or outside code left out, and the static call graphs."""
    truth, graph = load(repo, f"bundles/{project}/truth.json"), load(repo, f"bundles/{project}/graph.json")
    return (truth, [e for e in truth["edges"] if e[0] != "<entry>"], graph["nodes"],
            {tool: {tuple(e) for e in es} for tool, es in graph["static_edges"].items()})


def ground_truth(repo):
    out = ["GROUND TRUTH: calls recorded while each project's own tests ran. A path is one distinct caller-to-callee pair."]
    for project in ("click", "toolz"):
        truth, calls, nodes, static = edges(repo, project)
        pairs = {(a, b) for a, b, *_ in calls if a != b and nodes[b]["kind"] in ("function", "method")}
        n, both, suite = len(pairs), len(pairs & set().union(*static.values())), truth["suite"]
        out.append(f"- {project}: {suite['passed']:,} tests passed, {suite['failed']} failed, in {suite['seconds']} seconds. "
                   f"Recorded on {truth['generated_utc'][:10]} with Python {truth['python']}. {sum(e[4] for e in calls):,} calls recorded from inside the project, {n} distinct paths. "
                   f"Static analysis finds {both} of {n} ({both / n:.0%}) and misses {n - both}. "
                   f"Alone, PyCG finds {len(pairs & static['pycg'])} and Pyright {len(pairs & static['pyright'])}.")
    return "\n".join(out)


def study1(repo):
    r = load(repo, "results/resolve/learned.json")
    others = len(fnmatch.filter(repo.tracked, "results/resolve/*.sample.json")) - 2
    out = [f"STUDY 1: does this line of code call that function? {r['items']:,} questions about {r['callers']} calling functions in "
           f"click and toolz, drawn at random from those with at least one hard case. {r['real']} are real calls. Precision: of the "
           "calls claimed, how many were real. Recall: of the real calls, how many were found."]
    for title, part in (("All questions", "scores"), ("Only where several functions share the name", "shared")):
        out += ["", title + ":"] + [score(who, s["tp"], s["fp"], s["fn"]) for who, s in r[part].items()]
    for project in ("click", "toolz"):      # learned.json has no split by project, so count it from the recorded answers
        _, calls, _, static = edges(repo, project)
        asked = {(p["caller"], p["callee"]): p["p"] for p in r["predictions"] if p["repo"] == project}
        real = {(a, b) for a, b, *_ in calls} & asked.keys()
        said = {STATIC: set().union(*static.values()), "learned combiner": {k for k, p in asked.items() if p >= 0.5}}
        for model in r["llms"]:
            rows = load(repo, f"results/resolve/{project}.{re.sub('[:/]', '_', model)}.jsonl")
            said[model.split("/")[-1]] = {(a["caller"], c) for a in rows if not a.get("error") for c in a["called"]}
        out += ["", f"In {project} alone, {len(asked)} questions:"]
        out += [score(who, len(yes & real), len(yes & asked.keys() - real), len(real - yes)) for who, yes in said.items()]
    return "\n".join(out + ["", f"The learned combiner is a logistic regression scored with {r['folds']}-fold cross-validation, on "
        "functions it had not seen. Weights: " + ", ".join(f"{k} {v}" for k, v in r["weights"].items()) + ".",
        f"AI answers for {others} other projects are recorded too, but have no ground truth here and are in none of these scores."])


def study2(repo):
    cells = defaultdict(list)
    for path in fnmatch.filter(repo.tracked, "results/agent/*.jsonl"):
        for r in load(repo, path):
            cells[r["model"].split("/")[-1], r["condition"]].append(r)
    count = lambda rows: (f"{sum(r['pass'] for r in rows)} of {len(rows)} passed, {sum(r['wrong_edited'] for r in rows)} lines wrongly edited")
    agent = {k: rows for k, rows in cells.items() if k[1] != "-"}
    empty = [(k, r) for k, rows in agent.items() for r in rows if r["pass"] and not r["edits"]]
    out = [f"STUDY 2: can an AI agent rename a function whose name others share? {len(cells['oracle', '-'])} tasks, all in click. "
           "Passed means click's full test suite still passed afterwards.", "", "All three AI models together, by what the agent was shown:"]
    shown = {"grep": "text search (grep)", "static": "static analysis", "runtime": "runtime trace"}
    for cond, label in shown.items():
        blank = sum(k[1] == cond for k, _ in empty)
        out.append(f"- {label}: {count([r for k, rows in agent.items() if k[1] == cond for r in rows])}"
                   + (f" ({blank} of those passes changed nothing, see the caution)" if blank else ""))
    out += ["", "Each model:"]
    for (model, cond), rows in agent.items():
        failed = ", ".join(r["task"].split(":")[1] for r in rows if not r["pass"])
        out.append(f"- {model} with {shown[cond]}: {count(rows)}" + (f"; failed on {failed}" if failed else ""))
    out += ["", f"Without AI: regex find-and-replace, {count(cells['regex', '-'])}. The known right rename, {count(cells['oracle', '-'])}."]
    right = {r["task"].split(":")[1]: r["right_total"] for r in cells["oracle", "-"]}
    out.append(f"Lines that need changing: {sum(right.values())} in all, by task: " + ", ".join(f"{t} {n}" for t, n in right.items()) + ".")
    if empty:
        who = ", ".join(sorted({k[0] for k, _ in empty}))
        out.append(f"Caution: {len(empty)} of the passes ({who}) changed no code, because the model's reply was invalid. "
                   "The untouched code passes its tests, so they were counted as passes although nothing was renamed.")
    return "\n".join(out)


def pilot(repo):
    tasks = defaultdict(dict)
    for f in ("results/click.oracle.jsonl", "results/toolz.oracle.jsonl"):      # results/pilot/ is an abandoned run
        for r in load(repo, f):
            tasks[r["arm"], r["task"]][r["condition"]] = r["pass"]
    out = ["EARLIER PILOT: rename tasks done by a perfect editor (a script, not an AI) that may only change lines it is shown. "
           "It gives the best result possible with each kind of context. It is separate from Study 1 and Study 2."]
    for arm, label in (("treatment", "tasks where only the runtime trace sees some caller"),
                       ("placebo", "control tasks, where the runtime trace adds nothing")):
        runs = [t for (a, _), t in tasks.items() if a == arm]
        only = [sum(t[x] and not t[y] for t in runs) for x, y in (("fused", "static"), ("static", "fused"))]
        p = min(1, 2 * sum(math.comb(sum(only), k) for k in range(min(only) + 1)) / 2 ** sum(only))     # exact McNemar
        out.append(f"- {len(runs)} {label}: {sum(t['static'] for t in runs)} of {len(runs)} pass with static analysis alone, "
                   f"{sum(t['fused'] for t in runs)} of {len(runs)} with the runtime trace added. {only[0]} pass only with the "
                   f"runtime trace and {only[1]} pass only without it (exact two-sided McNemar test, p = {p:.1g}).")
    return "\n".join(out)


TOPICS = {"ground_truth": ground_truth, "study1": study1, "study2": study2, "pilot": pilot}


def read_results(repo, topic):
    want = re.sub(r"[^a-z0-9]", "", topic.lower())
    for name, show in TOPICS.items():
        if want == name.replace("_", ""):
            return show(repo)
    return f'No recorded results are called "{topic}". Choose one of: {", ".join(TOPICS)}.'


# Goes in the brief: the README's table reads as if an AI got 9 of 9
NOTE = ("In Study 2, the exact rename that got 9 of 9 is the known right answer, tried as a check. It is not an AI. How many the "
        "AI agents got right is not said above: use read_results.")


def tools(repo):
    """[(name, schema, function, what Jarvis says first)]"""
    return [("read_results", tool(
        "read_results", "Read the recorded numbers of one study. Recorded results settle any question about a number, score or count.",
        "topic", "ground_truth: calls recorded and how many static analysis finds. study1: precision, recall and F1 at spotting calls, "
        "and the learned combiner's weights. "
        "study2: AI agents renaming functions, and how many each got right, which the README leaves out. pilot: the earlier rename test with a perfect editor.", enum=list(TOPICS)),
        partial(read_results, repo), RESULTS_FIRST)]
