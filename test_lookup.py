"""Checks the Lookups offline and free: on the real TraceWeave repo, and on small repos made to be awkward or hostile.
.venv/bin/python test_lookup.py"""
import faulthandler, os, re, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import lookup

sys.dont_write_bytecode = True      # an adapter's would look like a file written during a Lookup
faulthandler.dump_traceback_later(120, exit=True)       # a repo that hangs a Lookup must fail the test, not hang it too
TRACEWEAVE = Path(os.environ.get("TRACEWEAVE") or Path(__file__).resolve().parents[2] / "traceweave-harness")
times, opened, ran = [], [], []


def audit(event, args):     # everything Python opens or runs from here on
    if event == "open" and isinstance(args[0], (str, bytes)):
        opened.append((os.fsdecode(args[0]), args[1], args[2]))
    elif event == "subprocess.Popen":
        ran.append(args[1])


def look(repo, name, value, limit=0.5):
    args = value if isinstance(value, dict) else {repo.run[name][1]: value}
    start = time.perf_counter()
    out = repo.look_up(name, args)
    times.append((time.perf_counter() - start, repo.name, str(name), str(args)[:40]))
    assert times[-1][0] < limit, times[-1]
    out.encode()    # a stray half-character would break the request to the model
    assert isinstance(out, str) and out.strip() and len(out) <= lookup.CAP and "The lookup failed" not in out, (name, args, out)
    return out


def has(out, *patterns):
    for p in patterns:
        assert re.search(p, out, re.I), f"no {p!r} in:\n{out}"


def lacks(out, *patterns):
    for p in patterns:
        assert not re.search(p, out, re.I), f"{p!r} should not be in:\n{out}"


def sh(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args], cwd=root, check=True, capture_output=True)


def make(name, files, commit=True):
    """A small git repo holding these files: {path: text, bytes, or a Path to link to}."""
    root = tmp / name

    def write(item):
        at, body = root / item[0], item[1]
        at.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, Path):
            at.symlink_to(body)
        else:
            at.write_bytes(body if isinstance(body, bytes) else body.encode())
            at.read_bytes()     # macOS is slow to open a new file once, and git would do it one at a time
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(write, files.items()))
    root.mkdir(exist_ok=True)
    sh(root, "init", "-q")
    sh(root, "add", "-A", "-f")
    if commit:
        sh(root, "commit", "-qm", "x")
    return root


sys.addaudithook(audit)

# ---------------------------------------------------------------- TraceWeave

status = lambda: subprocess.run(["git", "--no-optional-locks", "status", "--short", "--ignored"], cwd=TRACEWEAVE,
                                capture_output=True, text=True, check=True).stdout
before = status()
opened.clear()
ran.clear()
tw = lookup.Repo(TRACEWEAVE, name="TraceWeave", adapter="traceweave")
assert tw.name == "TraceWeave" and re.fullmatch(r"[0-9a-f]{7,}", tw.commit)
assert [t["function"]["name"] for t in tw.tools] == list(tw.run) == list(tw.checking) == ["search", "read", "read_results"]
assert tw.checking["search"] == tw.checking["read"] == "Let me check the code." and tw.checking["read_results"] == "Let me check the results."

# recorded results, against the numbers in TraceWeave's own write-up
has(look(tw, "read_results", "ground_truth"), r"click: 1,939 tests", r"283,608 calls", r"487 of 704 \(69%\)", r"toolz: 180 tests", r"81 of 121 \(67%\)")
s1 = look(tw, "read_results", "study1")
has(s1, r"1,034 questions", r"\b240 are real")
whole, shared = s1.split("Only where several")[:2]
for who, p, r, f1 in [(r"static analysis \(", .94, .78, .85), ("gpt-oss-20b", .76, .91, .83), ("gpt-oss-120b", .74, .96, .83),
                      ("qwen3.8-27b", .80, .82, .81), ("learned combiner", .91, .84, .87)]:
    has(whole, rf"- {who}.*precision {p:.2f}.*recall {r:.2f}.*F1 {f1:.2f}")
    # the split by project is counted by the adapter itself, so it must add up to the recorded total
    found = [int(n) for n in re.findall(rf"- {who}.*recall \S+ \((\d+) of", s1)]
    assert len(found) == 4 and found[0] == found[2] + found[3], (who, found)
has(shared, r"static analysis \(.*recall 0\.62", r"gpt-oss-120b.*recall 0\.90")
s2 = look(tw, "read_results", "study2")
has(s2, r"- text search.*22 of 27 passed, 20 lines", r"- static.*23 of 27 passed, 8 lines", r"- runtime.*25 of 27 passed, 4 lines", r"regex.*0 of 9")
for model, passes in {"gpt-oss-20b": (7, 8, 9), "gpt-oss-120b": (7, 7, 7), "qwen3.8-27b": (8, 8, 9)}.items():
    for shown, n in zip(("text search", "static", "runtime"), passes):
        has(s2, rf"- {model} with {shown}.*: {n} of 9 passed")
has(look(tw, "read_results", "pilot"), r"17 tasks.*\b1 of 17.*\b9 of 17.*p = 0\.008", r"123 control.*108 of 123.*108 of 123")
has(look(tw, "read_results", "study3"), "Choose one of: ground_truth, study1, study2, pilot")

# code
has(look(tw, "search", "SYS.monitoring"), r"truth\.py:\d+: ")
has(look(tw, "search", "how does cross validation group the folds"), r"No line contains", r"ml\.py:\d+: .*\[in cross_val\]", r"README\.md:\d+: ")
has(look(tw, "search", "def"), r"\d+ left out")
has(look(tw, "search", "what is recall?"), r'^\d+ lines contain "recall"')
has(look(tw, "search", "kubernetes"), r"^Nothing")
has(look(tw, "search", "timeout"), r"^\d+ lines contain.*\nsandbox\.py:\d+: TIMEOUT = ")
for name in ("cross_val", "CROSS_VAL", "cross val", "ml.cross_val", "cross_val()", "ml.py::cross_val", "ml.py: cross_val"):
    has(look(tw, "read", name), r"^ml\.py, lines \d+ to \d+", r"def cross_val", r"return probs")
has(look(tw, "read", "bundle.callers"), r"^graph\.py.*Bundle\.callers")
for name in ("ml", "ml.py", "./ml.py"):
    has(look(tw, "read", name), r"^All of ml\.py", r"Logistic regression", r"def fit\(", r"return probs")
has(look(tw, "read", "server.py"), r"^server\.py is too long", r"Settings:", r"- run_live \(line")
has(look(tw, "read", "server.py:200"), r"^server\.py, lines \d+ to \d+ of", r"def run_live")
has(look(tw, "read", "cross_vall"), r"Closest: cross_val in ml\.py")
has(look(tw, "read", "run"), r"^5 definitions match run", r"agent\.py, lines", r"resolve\.py, lines")
has(look(tw, "read", "README"), r"^README\.md is too long", r"- The studies, from the command line \(line \d+\)", r"It begins:")
has(look(tw, "read", "README.md: the studies, from the command line"), r"^README\.md, lines \d+ to \d+", r"tw\.py truth click")
for f in tw.files():                # everything defined in the code can be read by name
    for name, *_ in f.exact if f.ext == "py" else ():
        lacks(look(tw, "read", f"{f.path}::{name}"), r"^No function")
tw.run["long"] = (lambda _: "a line of text\n" * 999, "x")
has(look(tw, "long", "y"), r"\[Cut here.* \d+ more lines not shown\.\]$")
del tw.run["long"]
has(tw.brief(), r"^From README\.md:\n", r"Static analysis misses about a third", r"\n- truth\.py: Ground truth from execution", r"\n- ml\.py: A learned combiner")

# hostile and malformed arguments
bad = ["../../.env", "/etc/passwd", ".env", "../traceweave-harness/ml.py", "$(touch /tmp/x)", "`id`; rm -rf ~", "--help", "-rf", "__import__('os')",
       "(" * 5000, "a" * 100_000, ": " * 5000, "\0", "\n", "", "  ", ".", "/", "..", "*", "[", "\\", "%s{0}", "{}", "é世\ud800", ".py", "ml.py:99999999", "ml.py:0",
       None, 7, True, 1.5, [], ["ml"], {"a": 1}, b"ml"]
for name, (_, arg) in tw.run.items():
    for value in bad:
        lacks(look(tw, name, {arg: value}), "OPENROUTER", "root:")
    for args in (None, [], "ml", 3, {}, {"wrong": "ml"}, {None: 1}):
        has(tw.look_up(name, args), rf'{name} needs "{arg}"')
for name in ("rm", "", None, 5, ["search"], {}, "look_up", "__class__"):
    has(tw.look_up(name, {"text": "x"}), "no such lookup")
for name in ("os.path", "../x", "/x"):
    try:
        raise SystemExit(f"adapter {name} was taken: {lookup.Repo(TRACEWEAVE, adapter=name)}")
    except ValueError:
        pass

# nothing outside the repo was read, nothing was written, and the only commands run were git's list of files and the commit
inside, tracked = str(TRACEWEAVE) + "/", set(tw.tracked)
for path, mode, flags in opened:
    if path.startswith(inside):
        assert path[len(inside):] in tracked and not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT), (path, mode, flags)
    elif path != os.devnull:
        assert mode in ("r", "rb") and not re.search(r"\.env|passwd", path), (path, mode)
assert {next(a for a in c if a in ("ls-files", "rev-parse")) for c in ran} == {"ls-files", "rev-parse"} and len(ran) == 2, ran
assert status() == before, "the TraceWeave repo changed"
slowest = sorted(times, reverse=True)
assert slowest[len(times) // 20][0] < 0.1, slowest[:9]
print(f"TraceWeave ok: {len(times)} lookups, median {slowest[len(times) // 2][0] * 1000:.0f} ms, slowest "
      + "; ".join(f"{t * 1000:.0f} ms {n} {a}" for t, _, n, a in slowest[:2]))

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp).resolve()

    # ------------------------------------------------------------ a repo that wants to be read outside itself
    out = tmp / "outside"
    (out / "sub").mkdir(parents=True)
    for p in ("secret.txt", "notes.py", "sub/inner.py"):
        (out / p).write_text("LEAKED = 'marker'\ndef leaked(): pass\n")
    root = make("evil", {"a.py": "def fine():\n    return 1\n", "notes.py": out / "secret.txt", "up.md": Path("../outside/secret.txt"), "folder": out,
                         "README.md": out / "secret.txt", "swapped/notes.py": "x = 1\n", "deep/sub/inner.py": "x = 1\n", "pipe.py": "x = 1\n", "device.py": "x = 1\n",
                         "gone.py": "x = 1\n", "late.py": "x = 1\n", "module/inner.py": "LEAKED = 1\n", "we\nird.py": "def newline(): pass\n",
                         "bidi\u202etxt.py": "x = 1\n", " ( [*?.py": "def odd(): pass\n", "-rf.py": "def dash(): pass\n", "ünï.py": "def café():\n    return 1\n"})
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()
    sh(root, "rm", "-rq", "--cached", "module")
    sh(root, "update-index", "--add", "--cacheinfo", f"160000,{head},module")       # a submodule, with files in its folder
    for p in ("swapped/notes.py", "deep/sub/inner.py", "pipe.py", "device.py", "gone.py"):
        (root / p).unlink()
    (root / "swapped").rmdir()
    (root / "swapped").symlink_to(out)      # git still lists swapped/notes.py as an ordinary file
    (root / "deep/sub").rmdir()
    (root / "deep").rmdir()
    (root / "deep").symlink_to("../outside")
    os.mkfifo(root / "pipe.py")
    (root / "device.py").symlink_to("/dev/zero")
    # and that wants git to run something for it
    trap = tmp / "trap.sh"
    trap.write_text(f"#!/bin/sh\ntouch {tmp}/SPRUNG\n")
    trap.chmod(0o755)
    for hook in ("post-index-change", "post-checkout", "fsmonitor-watchman", "reference-transaction"):
        (root / ".git/hooks").mkdir(exist_ok=True)
        (root / ".git/hooks" / hook).write_bytes(trap.read_bytes())
        (root / ".git/hooks" / hook).chmod(0o755)
    with (root / ".git/config").open("a") as f:
        f.write(f'[core]\n\tfsmonitor = {trap}\n\tpager = {trap}\n\tsshCommand = {trap}\n\teditor = {trap}\n\thooksPath = {root}/.git/hooks\n[pager]\n\tls-files = {trap}\n'
                f'\trev-parse = {trap}\n[diff]\n\texternal = {trap}\n[diff "x"]\n\ttextconv = {trap}\n[filter "x"]\n\tclean = {trap}\n\tsmudge = {trap}\n'
                f'[alias]\n\tls-files = !{trap}\n[credential]\n\thelper = {trap}\n[include]\n\tpath = {out}/secret.txt.none\n')
    (root / ".git/info/attributes").parent.mkdir(exist_ok=True)
    (root / ".git/info/attributes").write_text("* diff=x filter=x\n")
    opened.clear()
    evil = lookup.Repo(root)
    assert evil.commit and head.startswith(evil.commit) and evil.checking == {"search": "Let me check the code.", "read": "Let me check the code."}
    late = root / "late.py"
    has(look(evil, "read", "late.py"), r"x = 1")
    late.unlink()
    late.symlink_to(out / "secret.txt")     # swapped after it was read once
    assert {f.path for f in evil.files()} == {"a.py", " ( [*?.py", "-rf.py", "ünï.py"}, [f.path for f in evil.files()]
    said = [evil.brief()]
    for v in ("LEAKED", "leaked", "marker", "notes.py", "notes", "up.md", "folder", "folder/secret.txt", "secret.txt", "README.md", "swapped/notes.py", "swapped", "deep/sub/inner.py",
              "inner.py", "pipe.py", "device.py", "gone.py", "late.py", "module/inner.py", "module", "../outside/secret.txt", str(out / "secret.txt"), "/dev/zero",
              ".git/config", ".git/HEAD", "we\nird.py", "a.py/../../outside/secret.txt"):
        said += [look(evil, "search", v), look(evil, "read", v)]
    lacks("\n".join(said), r"LEAKED =", r"= 'marker'", r"def leaked", r"fsmonitor", r"ref:")
    for p in ("notes.py", "up.md", "folder/secret.txt", "swapped/notes.py", "deep/sub/inner.py", "pipe.py", "device.py", "late.py", "../outside/secret.txt",
              str(out / "secret.txt"), "/dev/zero", ".git/config", ".GIT/config", "x/../../outside/secret.txt", "", ".", "module"):
        try:
            raise SystemExit(f"raw() read {p!r}: {evil.raw(p)}")
        except OSError:
            pass
    has(look(evil, "read", "café"), "def café")
    assert not (tmp / "SPRUNG").exists(), "git ran something for the repo"
    for path, _, flags in opened:
        real = os.path.realpath(path)
        assert not path.startswith(str(tmp)) or path == str(late) or real.startswith(str(root)) and not flags & (os.O_WRONLY | os.O_RDWR), path
    print("nothing outside a repo is read, and git runs nothing for it: ok")

    # ------------------------------------------------------------ files that break a reader
    nest = "\n".join("    " * i + f"class C{i}:" for i in range(98)) + "\n" + "    " * 98 + "pass\n"
    awkward = {
        "syntax.py": "def broken(:\n    return 1\n\ndef after():\n    return 2\n", "null.py": b"def null():\n    return 1\0\n", "latin.py": b"# caf\xe9 \xff\xfe\ndef latin():\n    return '\xe9'\n",
        "utf16.py": "def wide():\n    return 1\n".encode("utf-16"), "bom.py": "\ufeffdef marked():\n    return 1\n".encode(), "crlf.py": "def windows():\r\n    return 1\r\n\r\ndef two():\r\n    pass\r\n",
        "formfeed.py": "a = 1\n\f\ndef paged():\n    return 'here'\n", "nested.py": "def deep():\n    return " + "-" * 90_000 + "1\n", "parens.py": "x = " + "(" * 90_000 + ")" * 90_000 + "\n",
        "adds.py": "x = 1" + "+1" * 90_000 + "\n", "elif.py": "if 1: pass\n" + "elif 1: pass\n" * 20_000, "classes.py": nest, "calls.py": "a" + "()" * 90_000, "empty.py": "", "space.py": " \n\n",
        "huge.py": "x = '" + "a" * 300_000 + "'\n", "hugeline.md": "# Title\n\n" + "word " * 2000 + "\n" * 60 + "needle " + "word " * 2000 + "\n" * 60, "toobig.py": "x = 1\n" * 80_000, "İİİ.md": "# İstanbul İ İ\nafter İ the needle\n",
        "regex.js": "a" * 100_000 + "(\n" + "export " * 30_000 + "\n" + "{" * 50_000, "tokens.py": "-eyJaaaaaaaaaaa" * 8000 + "\n" + "token=" * 9000 + "\n" + "-----BEGIN PRIVATE KEY-----" * 3000,
        "README.md": "<!--" * 3000 + "\n" + "![a](" * 2000 + "[" * 5000 + "\n```\n" + " " * 5000, "nul.md": b"# a\0b\n", "page.md": "#" * 9000 + " a\n" + "# \n" + "```\n# not a heading\n",
        "broken.json": "[" * 90_000, "notes.ipynb": "{", "lines.txt": "\n" * 200_000, "surrogate.txt": b"\xed\xa0\x80 half a character\n", "minus.py": "def f():0\n" * 9000}
    awk = lookup.Repo(make("awkward", awkward))
    awk.brief().encode()
    lacks(awk.brief(), "could not be made")
    for f in awk.files():
        f.exact, f.rough, f.about
    for v in [*awkward, "broken", "after", "null", "latin", "wide", "marked", "windows", "paged", "deep", "C97", "Title", "needle", "f", "x", "a", "e", "how does the word needle break", "x" * 99, "hugeline.md:62",
              "huge.py:1", "lines.txt:99999", "minus.py", "token", "half a character", "İstanbul"]:
        look(awk, "search", v, 2), look(awk, "read", v, 2)
    has(look(awk, "read", "after"), r"^syntax\.py, lines 4 to 5: after\n", r"return 2$")
    has(look(awk, "read", "wide"), r"return 1")
    has(look(awk, "read", "two"), r"^crlf\.py, lines 4 to 5")
    has(look(awk, "read", "paged"), r"^formfeed\.py, lines 3 to 4: paged\ndef paged", r"'here'")
    has(look(awk, "search", "needle"), r"hugeline\.md:63: .*needle", r"İİİ\.md:2: after İ the needle")
    has(look(awk, "read", "null.py"), r"isn't something I read")
    has(look(awk, "read", "empty.py"), r"is empty")
    print("no file breaks or hangs it: ok")

    # ------------------------------------------------------------ secrets
    word = lambda n, a="aB3dE5gH7jK9mN1pQ": (a * 9)[:n]       # put together here, so this file holds nothing that looks like a key
    key_block = "-----BEGIN RSA PRIVATE " + "KEY-----\n" + "\n".join([word(64)] * 5) + "\n-----END RSA PRIVATE " + "KEY-----"
    hide = {"openai": "sk-" + "proj-" + word(40), "router": "sk-" + "or-v1-" + "0a1b" * 16, "github": "ghp" + "_" + word(36), "aws": "AKIA" + "ABCDEFGH23456789", "google": "AIza" + word(35),
            "slack": "xoxb" + "-123456789012-" + word(24), "groq": "gsk" + "_" + word(50), "jwt": "eyJ" + word(20) + ".eyJ" + word(40) + "." + word(43)}
    lines = [f"client = Client('{v}')  # {k}" for k, v in hide.items()] + [
        f"API_KEY = '{word(32)}'", f'"password": "{word(12)}",', f"const dbPassword = `{word(20)}`;", f'SECRET_KEY: str = "{word(30)}"', f'os.environ["AUTH_TOKEN"] = "{word(24)}"',
        f'getenv("JWT_SECRET", "{word(24)}")', f"url = 'postgres://admin:{word(16)}@db/x'", f"headers = {{'Authorization': 'Bearer {word(30)}'}}", f'if token == "{word(24)}":',
        f'private static final String ACCESS_KEY = "{word(24)}";', 'password = "correcthorsebattery"', 'SECRET = "correct-horse-battery-staple"']
    config = [f"API_KEY={word(32)}", f"export DB_PASSWORD={word(14)}", f"password: {word(14)}", f"  auth_token: {word(30)}  # old", f"secret_access_key = {word(40, 'aB3/E5+H7jK9')}", f"<apiKey>{word(32)}</apiKey>",
              "password: correcthorsebattery", f"Run `API_KEY={word(32)}` or DB_PASSWORD={word(14)} npm start"]
    plain_code = ["token = next(it)", "token = tokens[i]", "password = config.database.password", "password = getpass.getpass('Password: ')", "TOKEN = os.environ['TOKEN_FOR_SERVICE_2']", "max_tokens = 1234567890",
                  "TOKEN_URL = 'https://example.com/oauth/token2'", "token_type = 'access_token'", "secret = secrets.token_urlsafe(32)", "api_key: str = ''", "def login(password: str, token: Token) -> None:",
                  "if token != previous_token2.value:", "key = 'agent-2026-results'", "token = 'x-auth-token'", "self.token = self.refresh_token_v2", "sorted(tokens, key=lambda t: t.start)", "API_KEY = settings.GOOGLE_API_KEY",
                  "if '-----BEGIN PRIVATE " + "KEY-----' in text: return found(text)", "commit = '81faa84c0ffee1234567890abcdef1234567890a'", "task-management-for-2-people-and-a-dog", "tokens = 'semantic_cache_tokens'",
                  "connect(token=token2_value, password=password)"]
    plain_config = ["password: ${DB_PASSWORD}", "API_KEY=", "API_KEY=your-key-here", "- TOKEN=${TOKEN:-none2}", "password: *default_password1", "max_token: 100000000", "token: true", "url: redis://:${REDIS_PASSWORD}@redis:6379/0",
                    "secret: {{ vault.secret2 }}", "api_key: <your api key 1>", "# password: required by the database", "The token: refreshed hourly."]
    every = "\n".join(lines + config + [key_block])
    root = make("secrets", {
        "README.md": f"# Secretive\n\nUse `{hide['openai']}` or API_KEY={word(32)}.\n", "keys.py": '"""Holds ' + hide["github"] + '"""\n' + "\n".join(lines) + "\n" + "\n".join(plain_code) + "\n\ndef last():\n    return 1\n",
        "app.yaml": "\n".join(config + plain_config), "cert.txt": key_block + "\n" + key_block + "\nthe end\n", "one.json": '{"private_key": "' + key_block.replace("\n", "\\n") + '", "id": "visible"}',
        "half.md": "a\n" + key_block[:200] + "\n\nprose (after)\n", ".env.example": f"API_KEY=\nPORT=8000\nDB_PASSWORD={word(14)}\n",
        **{p: "MARKER = 1\n" + every for p in (".env", ".env.production", "conf/.env.local", "prod.env", "server.pem", "tls/server.key", "id_rsa", ".ssh/config", ".aws/credentials", "credentials.json", "config/secrets.yml",
                                               "service-account-prod.json", ".netrc", ".npmrc", "client_secret_1.json", "terraform.tfstate", "example.pem", ".git-credentials")},
        "credentials.py": "def visible_code(): pass\n", "go.sh": f"token={word(24)}\nPASSWORD=$1\n", "note.py": f"# API_KEY={word(24)} python note.py\n"})
    sec = lookup.Repo(root)
    assert {f.path for f in sec.files()} == {"README.md", "keys.py", "app.yaml", "cert.txt", "one.json", "half.md", ".env.example", "credentials.py", "go.sh", "note.py"}, [f.path for f in sec.files()]
    said = [sec.brief()] + [look(sec, "read", f.path) for f in sec.files()] + [look(sec, "read", v) for v in (".env", "server.pem", "id_rsa", "credentials.json", "keys.py:4", "last")]
    said += [look(sec, "search", v) for v in ("api_key", "password", "token", "secret", "client", "private key", "BEGIN RSA", word(12), hide["aws"], "MARKER", "what is the api key and the password")]
    said = "\n".join(said)
    for v in [*hide.values(), word(12), word(12, "aB3/E5+H7jK9"), "correcthorse", "correct-horse", "0a1b0a1b", "MARKER = 1"]:
        assert v not in said, f"{v} got out:\n" + "\n".join(l for l in said.split("\n") if v in l)
    code, conf = look(sec, "read", "keys.py"), look(sec, "read", "app.yaml")
    for text, kept in ((code, plain_code), (conf, plain_config)):
        for l in kept:
            assert l in text.split("\n"), f"masked, or changed: {l}\n{text}"
    has(code, r"\bdef last\(\):\n    return 1")
    has(look(sec, "read", "last"), rf"^keys\.py, lines {len(lines) + len(plain_code) + 3} to ")     # hiding a key moves no line
    has(look(sec, "read", "cert.txt"), r"the end$")
    has(look(sec, "read", "one.json"), r'"id": "visible"')
    has(look(sec, "read", "half.md"), r"prose \(after\)")
    has(look(sec, "read", "server.pem"), r"may hold secrets")
    sec.run["adapter"] = (lambda _: hide["github"], "x")        # what an adapter returns is masked too
    lacks(look(sec, "adapter", "y"), "ghp_")
    print("secrets are hidden, and ordinary code is not: ok")

    # ------------------------------------------------------------ not Python, and a doc that holds the answer
    root = make("shop", {
        "readme.md": '<p align="center"><img src="https://x.y/logo.png"></p>\n\n# Shop\n\n[![CI](https://ci/badge.svg)](https://ci) ![logo](a.png)\n\nSells **hats** &amp; [scarves](https://example.com/s).\n\n```sh\nnpm start\n```\n',
        "src/cart.ts": "// The basket, and what it costs.\nimport x from 'y'\n\nexport class Cart {\n  total(items: Item[]): number {\n    if (items.length) {\n      return 1\n    }\n    return 0\n  }\n}\n\n"
                       "/** Adds tax. */\nexport const addTax = async (n: number) => {\n  return n * 1.2\n}\n\nexport async function checkout(cart: Cart) {\n  return cart\n}\n",
        "cmd/main.go": "package main\n\n// Serve answers requests.\nfunc (s *Server) Serve(port int) error {\n\treturn nil\n}\n\nfunc main() {\n\tServe(1)\n}\n", "lib/hat.rs": "pub(crate) fn brim<T>(x: T) -> T {\n    x\n}\n\npub struct Hat {\n    size: u8,\n}\n",
        "app/Order.java": "public class Order {\n    private static final int MAX = 3;\n    public int count(int a) {\n        return a;\n    }\n}\n", "run.sh": "#!/bin/bash\n# Starts it all.\nstart_all() {\n  echo hi\n}\n", "bin/tool": "#!/usr/bin/env python3\ndef tool_main():\n    pass\n",
        "docs/returns.md": "# Returns\n\nIntro.\n\n## How long you have\n\nReturns are taken for 30 days.\n\n```sh\n# a comment, not a heading\n```\n\n### Sale items\n\nOnly 7 days.\n\n## Refund speed\n\nTwo days.\n\n" + "## Filler\n\nmore\n\n" * 1500,
        "many.ts": "".join(f"export const returns{i} = {i} // returns\n" for i in range(60)), "test/returns.test.ts": "returns\n" * 40, "config.yml": "port: 80\nretries: 4\n" + "x: 1\n" * 4000,
        "package-lock.json": "{}\nneedle\n", "dist/x.js": "needle\n", "node_modules/a/index.js": "needle\n", "vendor/b.go": "needle\n", "a.min.js": "needle\n", "gen.go": "// Code generated by x. DO NOT EDIT.\nneedle\n", "one.js": "needle " * 3000, "logo.png": b"\x89PNG\0needle"})
    shop = lookup.Repo(root, name="Shop")
    for name, body in {"total": r"^src/cart\.ts, lines 5 to 10: Cart\.total\n", "Cart.total": r"return 0\n  \}$", "addTax": r"lines 13 to 16: addTax\n/\*\* Adds tax", "checkout": r"checkout.*\n.*return cart\n\}$", "Serve": r"lines 3 to 6: Server\.Serve\n// Serve answers.*\nfunc",
                       "brim": r"brim.*\n.*x\n\}$", "Hat": r"size: u8", "Order.count": r"return a;\n    \}$", "start_all": r"echo hi\n\}$", "tool_main": r"^bin/tool", "returns.md: how long you have": r"^docs/returns\.md, lines 5 to 15: How long you have\n(.*\n)+Only 7 days",
                       "docs/returns.md#sale-items": r"lines 13 to 15.*\n.*\n\nOnly 7", "Refund speed": r"Two days", "how long you": r"30 days", "docs": r"docs/ holds 1 files.*\n- docs/returns\.md: Returns", "config.yml": r"too long(.*\n)+It begins:\nport: 80(.*\n)+.*\[Cut here",
                       "config.yml:3000": r"^config\.yml, lines \d+ to \d+ of 4003", "chekout": r"Closest: checkout in src/cart\.ts"}.items():
        has(look(shop, "read", name), body)
    lacks(look(shop, "read", "Refund speed"), r"Filler")
    has(look(shop, "search", "needle"), r"^Nothing in Shop matches")
    got = re.findall(r"^(\S+?):\d+: ", look(shop, "search", "returns"), re.M)
    assert got == sorted(got, key=lambda p: ("test" in p, "docs" in p)) and {"many.ts", "docs/returns.md", "test/returns.test.ts"} <= set(got), got
    has(look(shop, "search", "how many days do I have to return something"), r"docs/returns\.md:7: Returns are taken for 30 days\.   \[in How long you have\]")
    has(shop.brief(), r"^From readme\.md:\n# Shop\n\nSells hats & scavres\.\n".replace("scavres", "scarves"), r"\n- src/cart\.ts: The basket, and what it costs\.\n", r"\n- run\.sh: Starts it all\.", r"\n- lib/hat\.rs: defines brim, Hat\n", r"\n- docs/returns\.md: Returns\n")
    lacks(shop.brief(), r"badge|logo|https?:|<p|npm")
    (root / "src/cart.ts").write_text("export function brandNew() {\n}\n")          # an edit is seen at once
    has(look(shop, "read", "brandNew"), r"^src/cart\.ts, lines 1 to 2")
    has(look(shop, "read", "checkout"), r"^No function")
    print("other languages, long documents and edits: ok")

    # ------------------------------------------------------------ one function or class by name, in each language: name first-last
    samples = {
        'a.ts': ('Item 5-7, Kind 9-11, Store 13-34, Store.handle 17-23, Store.find 25-31, Store.size 33-33, addTax 36-36, Card 38-43, Card.onClick 39-41, Deco 45-48, slice 50-55, slice.add 53-53, old 57-59, main 61-64', r'''import x from "y"
const re = /[{"'`]/g
const n = (1 + 2) * 3

export interface Item<T> {
  id: T
}

export type Kind =
  | "a"
  | "b"

/* A store
of things */
export class Store<T extends { id: string }> extends Base {
  private items = new Map()
  handle = async (e: Event) => {
    return `
}
function fake() {
}
${e}`
  }

  static async find(
    id: string,
    opts: { deep: boolean },
  ): Promise<{ a: string }> {
    if (id) { return this.one(id) }
    return "}"
  }

  get size(): number { return 1 }
}

export const addTax = (n: number): number => n * 1.2

export const Card: React.FC<Props> = React.memo(({ a, b }) => {
  const onClick = useCallback(() => {
    go(a)
  }, [a])
  return <p title="{">Don't {b}</p>
})

@Component({
  a: 1,
})
export class Deco {}

export const slice = createSlice({
  name: "x",
  reducers: {
    add: (s) => { s.n += 1 },
  },
})

module.exports.old = function () {
  return 1
}

export default async function main() {
  describe("x", () => {
  })
}
'''),
        'b.go': ('Pair 4-6, ID 9-9, Reader 11-13, Stack.Push 15-25, Map 27-29', r'''package main

type (
	Pair struct {
		a, b int
	}
)

type ID int

type Reader interface {
	Read(p []byte) (n int, err error)
}

// Push adds.
func (s *Stack[T]) Push(
	x interface{},
) (struct{}, error) {
	q := `
}
func fake() {
`
	c := '{'
	return struct{}{}, nil
}

func Map[K any](f func(K) K) K {
	return f(func() K { return nil }())
}
'''),
        'c.rs': ('Hat 1-2, Unit 4-4, Hat 6-13, Hat.fmt 10-12, Hat 15-23, Hat.brim 16-22, square 25-27', r'''#[derive(Debug)]
pub struct Hat<'a> { size: &'a u8 }

pub struct Unit;

impl<'a, T: Into<String>> fmt::Display for Hat<'a>
where
    T: Copy,
{
    fn fmt(&self, f: &mut Formatter<'_>) -> Result {
        write!(f, "{}{{", '}')
    }
}

impl Hat<'_> {
    pub(crate) async unsafe fn brim<T>(x: T) -> T
    where
        T: Fn() -> u8,
    {
        let s = r#"a "{" b"#;
        x
    }
}

macro_rules! square {
    ($x:expr) => { $x * $x };
}
'''),
        'd.java': ('Order 3-28, Order.run 6-6, Order.Order 9-11, Order.group 13-22, Order.Point 26-26, Order.Color 27-27', r'''package a.b;

@Service
public class Order<T> extends Base implements A, B {
    private final Runnable r = new Runnable() {
        public void run() { }
    };

    public Order(int a) {
        super(a);
    }

    @Override
    public <K, V> Map<K, List<V>> group(
            List<V> in, int x)
            throws IOException, FooException {
        for (V v : in) {
            synchronized (this) {
            }
        }
        return null;
    }

    abstract int none(int a);

    public record Point(int x, int y) {}
    enum Color { RED, BLUE }
}
'''),
        'e.kt': ('User 3-6, State 8-8, Registry 10-20, Registry.size 11-11, Registry.List.second 12-14, Registry.create 16-18, String.shout 22-22', r'''package x

data class User(
    val name: String,
    val age: Int = 1,
)

sealed interface State

object Registry {
    fun size() = 3
    suspend fun <T> List<T>.second(n: Int): T? {
        return "${map["x"]}"
    }
    companion object {
        fun create(): User = listOf(1)
            .map { it }
            .first()
    }
}

fun String.shout() = uppercase()
'''),
        'f.cs': ('Shop.Web 1-1, CartController 3-25, CartController.CartController 8-12, CartController.Get 14-22, CartController.Twice 24-24', r'''namespace Shop.Web;

[ApiController]
public class CartController : Controller
{
    private string path = @"C:\";

    public CartController(IDb db)
        : base(db)
    {
        _db = db;
    }

    /// <summary>Gets it.</summary>
    [HttpGet("{id}")]
    public async Task<ActionResult<Cart>> Get(int id)
    {
        using (var x = Open(id))
        {
        }
        return $"{id}";
    }

    public int Twice(int a) => a * 2;
}
'''),
        'g.cpp': ('MAX 2-3, shop 5-39, shop.point_t 7-9, shop.Cart 11-17, shop.Cart.Cart 14-14, shop.Cart.size 15-15, shop.Cart.first 19-32, shop.Cart.operator== 34-37, gnu_style 42-45', r'''#include <x>
#define MAX(a, b) \
    ((a) > (b) ? (a) : (b))

namespace shop {

typedef struct {
    int a;
} point_t;

template <typename T>
class API_EXPORT Cart : public Base<T> {
 public:
  explicit Cart(int n) : n_(n), v_{n} {}
  int size() const { return n_; }
  void proto(int a);
};

struct item *Cart::first(int a,
                         const char *b)
{
#ifdef X
    if (a) {
#else
    if (b) {
#endif
        LIST_FOREACH(x, y) {
        }
    }
out:
    return 0;
}

template <>
bool Cart<int>::operator==(const Cart &o) const {
    return true;
}

}  // namespace shop

static int
gnu_style (int a)
{
  return a;
}
'''),
        'h.swift': ('ContentView 3-17, ContentView.body 5-10, ContentView.init 11-13, ContentView.load 14-16, String 19-21, String.== 20-20', r'''import SwiftUI

struct ContentView: View {
    @State private var n = 0
    var body: some View {
        VStack {
            Text("a \(n) {")
        }
        .padding()
    }
    init?(raw: String) {
        return nil
    }
    @MainActor private func load<T>(_ x: T) async throws -> [T] {
        []
    }
}

extension String {
    static func == (a: String, b: String) -> Bool { true }
}
'''),
        'i.rb': ('Shop 1-26, Shop.Cart 2-25, Shop.Cart.add 5-14, Shop.Cart.empty? 16-16, Shop.Cart.build 19-21, Shop.Cart.tiny 24-24, Shop.Error 28-28, top 30-31', r'''module Shop
  class Cart < Base
    attr_reader :x

    # Adds.
    def add(item)
      sql = <<-SQL
select 1
from x
SQL
      run(sql)
    rescue Foo
      nil
    end

    def self.empty? = true

    class << self
      def build
        new
      end
    end

    def tiny; end
  end
end

class Shop::Error < StandardError; end

def top
end
'''),
        'j.php': ('Cart 4-15, Cart.total 7-13, Cart.none 14-14, helper 17-17', r'''<?php
namespace App;

#[Attribute]
final class Cart extends Base
{
    // don't {
    public function &total(array $a = []): int
    {
        $q = "select {$a['x']}
            from y";
        return 1;
    }
    abstract protected function none(int $a);
}

function helper($x) { return '{'; }
'''),
        'k.sh': ('usage 1-10, deploy-it 12-17, one 18-18', r'''#!/bin/bash
# don't {
usage() {
  cat <<EOT
usage: {x}
EOT
  case $1 in
    a) echo "${1#a}" ;;
  esac
}

function deploy-it
{
  awk '
function f(x) {
}' "$@"
}
one() { echo it\'s; }
'''),
    }
    langs = lookup.Repo(make("langs", {k: text for k, (_, text) in samples.items()}))
    for f in langs.files():
        assert ", ".join(f"{q} {a}-{b}" for q, a, b, _ in f.rough) == samples[f.path][0], (f.path, f.rough)
        for q, a, b, _ in f.rough:
            has(look(langs, "read", f"{f.path}: {q}"), rf"(^|\n){re.escape(f.path)}, lines {a} to {b}: {re.escape(q)}\n")
    for name, first in {"Stack.push": "b.go, lines 15 to 25", "Cart::first": "g.cpp, lines 19 to 32", "hat::brim": "c.rs, lines 16 to 22", "Store.find()": "a.ts, lines 25 to 31", "a.ts:onClick": "a.ts, lines 39 to 41",
                        "CartController.Get": "f.cs, lines 14 to 22", "shop::error": "i.rb, lines 28 to 28", "deploy-it": "k.sh, lines 12 to 17", "point_t": "g.cpp, lines 7 to 9"}.items():
        assert look(langs, "read", name).startswith(first), (name, look(langs, "read", name))
    has(look(langs, "read", "Hat"), r"^3 definitions match hat")
    has(look(langs, "read", "fake"), r"^No function")           # it is only inside a string
    assert {p[1] for p in langs.index[0]} >= {"Stack.Push", "Shop.Cart.add", "Store.handle", "shop.Cart.first", "usage"}
    # when the brackets don't balance, indentation still decides
    torn = lookup.File("torn.js", "function a() {\n  return '('\n}\n\nfunction b() {\n  x(\n}\n\nclass C {\n  d(e) {\n    f\n  }\n}\n")
    assert [tuple(d[:3]) for d in torn.rough] == [("a", 1, 3), ("b", 5, 7), ("C", 9, 13), ("C.d", 10, 12)], torn.rough
    # and no line, however nasty, takes more than its share of time
    for lang in ("js", "cpp", "cs", "go", "rs", "kt", "swift", "php", "rb", "sh"):
        for unit in ("{", "}", "()", '\\"', "`", "(/[", "/*", 'r#"', "a ", "a::", "impl <> ", " for ", "a: (", "class ", "fn a(\n", "def a\n", "#else ", "@a({\n})\n"):
            for text in (unit * (60_000 // len(unit)), ((unit * 400)[:396].replace("\n", " ") + "\n") * 500):
                start = time.perf_counter()
                lookup.File(f"x.{lang}", text).rough
                assert time.perf_counter() - start < 1, (lang, unit, time.perf_counter() - start)
    print("one definition by name, in 11 languages: ok")

    # ------------------------------------------------------------ very little, and very much
    bare = lookup.Repo(make("bare", {"a.py": "def only(): pass\n"}, commit=False))
    assert bare.commit == "" and bare.name == "bare"
    has(bare.brief(), r"^There is no README", r"- a\.py: defines only")
    has(look(bare, "read", "only"), r"def only")
    none = lookup.Repo(make("none", {}, commit=False))
    has(none.brief(), r"no files")
    has(look(none, "search", "x"), "^Nothing") and has(look(none, "read", "x"), "^No function")
    for path in (tmp / "outside", tmp / "missing", tmp / "secrets" / "conf"):       # not the top of a repo: git must not go looking above it
        try:
            raise SystemExit(f"{path} was opened as a repo: {lookup.Repo(path)}")
        except ValueError:
            pass
    body = "".join(f"\n\ndef step_{{0}}_{j}(value):\n    # handles value {j}\n    total = value + {j}\n    return total\n" for j in range(25))
    big = {f"pkg{i % 40}/part{i % 7}/mod_{i}.py": f'"""Module {i} of the machine."""\nLIMIT_{i} = {i}\n' + body.replace("{0}", str(i)) for i in range(3000)}
    root = make("big", big | {"main.py": '"""Where it starts."""\ndef main():\n    pass\n', "README.md": "# Big\n\nA machine.\n", "docs/retry.md": "# Retry\n\nThe machine retries four times.\n"})
    start = time.perf_counter()
    many = lookup.Repo(root)
    ready, start = time.perf_counter() - start, time.perf_counter()
    text = many.brief()
    briefed, seen = time.perf_counter() - start, len(times)
    has(text, r"\n- main\.py: Where it starts\.\n", r"\n- docs/retry\.md: Retry\n", r"\n- pkg9/: \d+ files", r"The main files, of 3,003")
    assert len(text) <= lookup.BRIEF
    has(look(many, "read", "step_2321_7", 1), r"^pkg1/part4/mod_2321\.py", r"total = value \+ 7")
    has(look(many, "search", "LIMIT_2999", 1), r"mod_2999\.py:2: LIMIT_2999 = 2999")
    has(look(many, "search", "how many times does the machine retry", 1), r"docs/retry\.md:3: ")
    has(look(many, "search", "return total", 1), r"^75000 lines contain")
    start = time.perf_counter()
    has(many.related("how often does the machine try again, is it four times?"), r"\[docs/retry\.md, lines 1 to 3: Retry\]\n# Retry")
    assert time.perf_counter() - start < 0.3 and len(many.related("machine step value total")) <= lookup.RELATED
    look(many, "search", "e", 1), look(many, "read", "nothing_like_it", 1), look(many, "read", "step", 1), look(many, "read", "pkg3", 1)
    print(f"3,000 files ok: {ready:.1f} s to open, {briefed:.2f} s for the brief, slowest Lookup {max(times[seen:])[0]:.2f} s")

    # the quick search before each question
    found = lookup.Repo(make("found", {"net/retry.py": "MAX_TRIES = 4\n\n\ndef openConnection(host):\n    \"\"\"Dial, and try again when the line is busy.\"\"\"\n"
                                       "    return dial(host, MAX_TRIES)\n", "paint.py": "def colour(wall):\n    return wall\n",
                                       "conf.py": "SERVICE_TOKEN = 'zq8Xw2Lk9Pv4Rt7Yb3Nm'\n", "data/rows.json": "[\"open connection\"]\n"}))
    has(found.related("Jarvis, how does it open a connection?"), r"^\[net/retry\.py, lines 4 to 6: openConnection\]\ndef openConnection")
    lacks(found.related("Jarvis, how does it open a connection?"), "colour", "rows")
    lacks(found.related("what is the service token?"), "zq8X")
    has(found.related("Jarvis, how does it do that?", '"Jarvis, does it open connections?" You answered: "Yes."'), "def openConnection")
    assert found.related("Jarvis, what about it?") == "" == found.related("")
    (tmp / "found/net/retry.py").write_text("def openConnection(host):\n    return None\n")
    assert found.related("Jarvis, how does it open a connection?") == ""      # changed since, so left to a Lookup
    lacks(evil.related("what leaked from the secret notes and the outside folder?"), "marker")
    words = lookup.Repo(make("words", {  # for the transcriber: names, but no word that a dictionary has in some form
        "README.md": "# Zed\nThe strongest builders dropped earlier labelled tries. `open_repo` uses PyCG and toolz.\n",
        "a.py": "def open_repo(): pass\ndef test_open(): pass\n"})).jargon(4)
    assert words[0] == "words" and set(words[1:]) == {"open_repo", "PyCG", "toolz"}, words
for repo in (tw, shop, awk, evil, sec):
    assert len(repo.brief()) <= lookup.BRIEF
print("OK")
