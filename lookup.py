"""Lookups: read-only checks in TraceWeave's code and recorded results.

The arguments come from a language model, so they are only ever compared with text already read. None of them
reaches the filesystem, a shell or eval: files come from git's own list or from the fixed paths below."""
import ast, difflib, json, math, os, re, subprocess
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

REPO = Path(os.environ.get("TRACEWEAVE") or Path(__file__).resolve().parents[2] / "traceweave-harness")
CAP = 12000     # characters in any result: enough for all but the two longest modules in full
HITS = 12       # lines in a search result
STATIC = "PyCG ∪ Pyright"
WHO = {STATIC: "static analysis (PyCG and Pyright)", "majority of the 3 LLMs": "majority vote of the 3 AI models",
       "static ∪ any LLM": "static analysis or any AI model says yes"}
FILLER = set("a an and are as at be by can code do does for from function how in is it its of on or that the their "
             "this to use used uses using was we what when where which who why with you".split())


# ---------------------------------------------------------------- code

@lru_cache(maxsize=None)
def paths():
    out = subprocess.run(["git", "ls-files", "-z", "*.py"], cwd=REPO, capture_output=True, text=True, check=True, timeout=5)
    # the main modules first, tests last: hits are shown in this order
    return sorted(filter(None, out.stdout.split("\0")), key=lambda p: (p.startswith("tests/"), p))


def sources():
    return {p: (REPO / p).read_text(errors="replace") for p in paths() if (REPO / p).is_file()}


@lru_cache(maxsize=64)      # keyed by the text itself, so an edited file is parsed again
def defs(path, text):
    """[(dotted name, first line, last line, first line of its docstring)] for every function and class in a file."""
    out = []

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            name = prefix
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{child.name}."
                first = min([child.lineno] + [d.lineno for d in child.decorator_list])
                out.append((name[:-1], first, child.end_lineno, (ast.get_docstring(child) or "").split("\n")[0]))
            walk(child, name)
    walk(ast.parse(text), "")
    return out


def search_code(text):
    lines = []      # (file, line number, code, the function it is in)
    for path, source in sources().items():
        owner = {}
        for name, first, last, _ in defs(path, source):     # outer before inner, so the innermost wins
            owner.update(dict.fromkeys(range(first, last + 1), name))
        lines += [(path, n, code.strip(), owner.get(n, "")) for n, code in enumerate(source.splitlines(), 1) if code.strip()]
    phrase = " ".join(text.lower().split())
    hits = [l for l in lines if phrase in l[2].lower()]
    hits.sort(key=lambda l: not re.match(r"(async )?def |class |[A-Z][A-Z_]+\b.*=", l[2]))    # definitions and settings first
    head = f'{len(hits)} lines contain "{phrase}"'
    if not hits:
        words = {re.sub(r"(ing|ed|es|s)$", "", w) if len(w) > 5 else w for w in re.findall(r"[a-z0-9]+", phrase.replace("_", " "))
                 if w not in FILLER and len(w) > 1}
        found = [{w for w in words if w in l[2].lower()} for l in lines]
        nearby = defaultdict(set)       # all the words found anywhere in a function
        for l, ws in zip(lines, found):
            nearby[l[0], l[3]] |= ws
        rarity = {w: 1 / n for w, n in Counter(w for ws in found for w in ws).items()}
        weigh = lambda l, ws: (len(ws) + len(nearby[l[0], l[3]]), sum(rarity[w] for w in ws))
        ranked = sorted((weigh(l, ws), -i) for i, (l, ws) in enumerate(zip(lines, found))
                        if ws and 2 * len(nearby[l[0], l[3]]) >= len(words))
        hits = [lines[-i] for _, i in reversed(ranked)]
        if not hits:
            return f'Nothing in the TraceWeave code matches "{phrase}". Try one distinctive word, or a function name.'
        head = f'No line contains "{phrase}" exactly. {len(hits)} lines match some of the words, best first'
    more = f", {len(hits) - HITS} left out" if len(hits) > HITS else ""
    return "\n".join([f"{head}{more}:"] + [f"{p}:{n}: {code[:160]}" + (f"   [in {where}]" if where else "")
                                           for p, n, code, where in hits[:HITS]])


def key(name):
    """'ml.py', 'Bundle.callers()' and 'cross val' in one form, so they can be compared: lower case, letters, digits, dots."""
    name = re.sub(r"\.py\b|\(.*", "", name.lower())
    return re.sub(r"[^a-z0-9.]", "", re.sub(r"::|/", ".", name)).strip(".")


def read_function(name):
    files, want = sources(), key(name)
    if not want:
        return "Give the name of a function, class or module, such as cross_val or ml.py."
    known = [(key(p) + "." + key(d[0]), p, d) for p, text in files.items() for d in defs(p, text)]
    found = [(p, d) for k, p, d in known if ("." + k).endswith("." + want)]
    modules = [p for p in files if ("." + key(p)).endswith("." + want)]
    if modules and (not found or ".py" in name.lower()):
        p = modules[0]
        listing = [f"- {q} (line {first})" + (f": {doc}" if doc else "") for q, first, _, doc in defs(p, files[p])]
        if len(files[p]) < CAP - 100:
            return f"All of {p}:\n{files[p]}"
        tree = ast.parse(files[p])
        settings = [ast.get_source_segment(files[p], n)[:160].split("\n")[0] for n in tree.body
                    if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "").isupper()]
        return "\n".join([f"Module {p}", ast.get_docstring(tree) or "(no docstring)", "", "Settings:"] + (settings or ["(none)"])
                         + ["", "Defines:"] + listing)
    if found:
        shown = [f"{p}, lines {first} to {last}: {q}\n" + "\n".join(files[p].splitlines()[first - 1:last])
                 for p, (q, first, last, _) in found]
        if len(found) == 1 or sum(map(len, shown)) < CAP - 100:
            return "\n\n".join(([f"{len(found)} definitions match {want}."] if len(found) > 1 else []) + shown)
        return "\n".join([f"{len(found)} definitions match {want}. Ask again for one of these:"]
                         + [f"- {key(p)}.{q}" + (f": {doc}" if doc else "") for p, (q, _, _, doc) in found])
    names = {k.rsplit(".", 1)[-1]: f"{d[0]} in {p}" for k, p, d in known} | {key(p): f"module {p}" for p in files}
    last = want.rsplit(".", 1)[-1]
    near = [n for n in names if len(last) > 2 and last in n][:4] + difflib.get_close_matches(last, names, 4)
    return f'No function, class or module is called "{name}". ' + (
        "Closest: " + "; ".join(names[n] for n in dict.fromkeys(near)) + ". " if near else "") + "Or try search_code."


@lru_cache(maxsize=1)
def outline():
    """One line on what each main file is for, from its docstring, so the model knows where to look."""
    lines = []
    for path, text in sources().items():
        if "/" not in path:
            about = " ".join((ast.get_docstring(ast.parse(text)) or "").split("\n\n")[0].split())
            lines.append(f"- {path}: {about[:120]}")
    return "\n".join(lines)


# ---------------------------------------------------------------- recorded results

def load(path):
    text = (REPO / path).read_text()
    return [json.loads(l) for l in text.splitlines()] if path.endswith("l") else json.loads(text)


def score(who, tp, fp, fn):
    return (f"- {WHO.get(who, who)}: precision {tp / (tp + fp):.2f} ({tp} of {tp + fp}), recall {tp / (tp + fn):.2f} "
            f"({tp} of {tp + fn}), F1 {2 * tp / (2 * tp + fp + fn):.2f}")


def edges(repo):
    """What the test run recorded, calls made by tests or outside code left out, and the static call graphs."""
    truth, graph = load(f"bundles/{repo}/truth.json"), load(f"bundles/{repo}/graph.json")
    return (truth, [e for e in truth["edges"] if e[0] != "<entry>"], graph["nodes"],
            {tool: {tuple(e) for e in es} for tool, es in graph["static_edges"].items()})


def ground_truth():
    out = ["GROUND TRUTH: calls recorded while each project's own tests ran. A path is one distinct caller-to-callee pair."]
    for repo in ("click", "toolz"):
        truth, calls, nodes, static = edges(repo)
        pairs = {(a, b) for a, b, *_ in calls if a != b and nodes[b]["kind"] in ("function", "method")}
        n, both, suite = len(pairs), len(pairs & set().union(*static.values())), truth["suite"]
        out.append(f"- {repo}: {suite['passed']:,} tests passed, {suite['failed']} failed, in {suite['seconds']} seconds. "
                   f"Recorded on {truth['generated_utc'][:10]} with Python {truth['python']}. {sum(e[4] for e in calls):,} calls recorded from inside the project, {n} distinct paths. "
                   f"Static analysis finds {both} of {n} ({both / n:.0%}) and misses {n - both}. "
                   f"Alone, PyCG finds {len(pairs & static['pycg'])} and Pyright {len(pairs & static['pyright'])}.")
    return "\n".join(out)


def study1():
    r = load("results/resolve/learned.json")
    others = len(list((REPO / "results/resolve").glob("*.sample.json"))) - 2
    out = [f"STUDY 1: does this line of code call that function? {r['items']:,} questions about {r['callers']} calling functions in "
           f"click and toolz, drawn at random from those with at least one hard case. {r['real']} are real calls. Precision: of the "
           "calls claimed, how many were real. Recall: of the real calls, how many were found."]
    for title, part in (("All questions", "scores"), ("Only where several functions share the name", "shared")):
        out += ["", title + ":"] + [score(who, s["tp"], s["fp"], s["fn"]) for who, s in r[part].items()]
    for repo in ("click", "toolz"):     # learned.json has no split by project, so count it from the recorded answers
        _, calls, _, static = edges(repo)
        asked = {(p["caller"], p["callee"]): p["p"] for p in r["predictions"] if p["repo"] == repo}
        real = {(a, b) for a, b, *_ in calls} & asked.keys()
        said = {STATIC: set().union(*static.values()), "learned combiner": {k for k, p in asked.items() if p >= 0.5}}
        for model in r["llms"]:
            rows = load(f"results/resolve/{repo}.{re.sub('[:/]', '_', model)}.jsonl")
            said[model.split("/")[-1]] = {(a["caller"], c) for a in rows if not a.get("error") for c in a["called"]}
        out += ["", f"In {repo} alone, {len(asked)} questions:"]
        out += [score(who, len(yes & real), len(yes & asked.keys() - real), len(real - yes)) for who, yes in said.items()]
    return "\n".join(out + ["", f"The learned combiner is a logistic regression scored with {r['folds']}-fold cross-validation, on "
        "functions it had not seen. Weights: " + ", ".join(f"{k} {v}" for k, v in r["weights"].items()) + ".",
        f"AI answers for {others} other projects are recorded too, but have no ground truth here and are in none of these scores."])


def study2():
    cells = defaultdict(list)
    for f in sorted((REPO / "results/agent").glob("*.jsonl")):
        for r in load(f"results/agent/{f.name}"):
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


def pilot():
    tasks = defaultdict(dict)
    for f in ("results/click.oracle.jsonl", "results/toolz.oracle.jsonl"):      # results/pilot/ is an abandoned run
        for r in load(f):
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


def read_results(topic):
    want = re.sub(r"[^a-z0-9]", "", topic.lower())
    for name, show in TOPICS.items():
        if want == name.replace("_", ""):
            return show()
    return f'No recorded results are called "{topic}". Choose one of: {", ".join(TOPICS)}.'


# ---------------------------------------------------------------- what the model can call

def tool(name, description, arg, about, **extra):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": {arg: {"type": "string", "description": about, **extra}},
        "required": [arg], "additionalProperties": False}}}


TOOLS = [
    tool("search_code", "Find where something is in TraceWeave's Python code. Returns matching lines with file, line number and "
         "function. Use it when you don't know the function's name.",
         "text", "A word or short phrase likely to be in the code, such as 'sys.monitoring' or 'temperature'."),
    tool("read_function", "Read the source of one function, method or class by name, or a whole file, by its name. Code settles how "
         "something works.", "name", "Such as 'cross_val', 'Bundle.callers' or 'ml.py'."),
    tool("read_results", "Read the recorded numbers of one study. Recorded results settle any question about a number, score or count.",
         "topic", "ground_truth: calls recorded and how many static analysis finds. study1: precision, recall and F1 at spotting calls, "
         "and the learned combiner's weights. "
         "study2: AI agents renaming functions. pilot: the earlier rename test with a perfect editor.", enum=list(TOPICS)),
]
RUN = {"search_code": (search_code, "text"), "read_function": (read_function, "name"), "read_results": (read_results, "topic")}


def look_up(name, args):
    """Run one Lookup. Always returns text of at most CAP characters, and never raises."""
    if not isinstance(name, str) or name not in RUN:
        return f"There is no such lookup. Choose one of: {', '.join(RUN)}."
    run, arg = RUN[name]
    value = args.get(arg) if isinstance(args, dict) else None
    if not isinstance(value, str) or not value.strip():
        return f'{name} needs "{arg}", as text that is not empty.'
    try:
        out = run(value.strip()[:100].encode(errors="replace").decode())
    except Exception as e:
        return f"The lookup failed ({type(e).__name__}), so nothing was checked."
    if len(out) <= CAP:
        return out
    kept = out[:CAP - 80].rsplit("\n", 1)[0]
    return f"{kept}\n[Cut here to keep it short: {out.count(chr(10)) - kept.count(chr(10))} more lines not shown.]"
