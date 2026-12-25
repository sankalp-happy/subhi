"""Brings Jarvis into a call when asked over HTTP, so that a phone can do it. The requests are in docs/plan-remote.md.

  python server.py [port]        8787 unless given. Ctrl+C makes Jarvis leave, then stops

It listens on this Mac only: `tailscale serve` is what lets the Host's own devices reach it. GET / is a page to run it
from, and there are an icon and a name for a phone's home screen. Every other request needs the token in .env, made here
the first time, which the page gets in exchange for a code shown in this terminal. SUBHI_BUDGET, also in .env, is the
most a month may cost in dollars."""
import asyncio, base64, collections, functools, hashlib, hmac, json, math, os, re, secrets, subprocess, sys, threading, time
import traceback, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import brain, call, repos

HERE = Path(__file__).resolve().parent
ENV = HERE / ".env"
# What anyone who can reach us may read, so nothing secret goes in these. No other file is ever served.
FILES = {"/": ("page.html", "text/html; charset=utf-8"), "/icon.png": ("icon.png", "image/png"),
         "/font.woff2": ("font/familjen-grotesk.woff2", "font/woff2"),
         "/manifest.json": ("manifest.json", "application/manifest+json")}
LEDGER = HERE / "build/calls.jsonl"  # when, minutes, questions and cost of each call, and nothing about what was said
PORT = 8787  # not 8765: that is where TraceWeave shows its results page
BUDGET = 1.0
BIGGEST = 10_000  # bytes in a request
CODE_LASTS, CODE_TRIES = 600, 5  # seconds, and wrong guesses by everyone together
# A web page can only point a name of its own at this Mac, so any other name means a page is behind the request.
OURS = re.compile(r"(localhost|127\.0\.0\.1|([a-z0-9-]+\.)+ts\.net)(:\d{1,5})?", re.I | re.A)


class Refusal(Exception):
    def __init__(self, http, code, message):
        self.http, self.reply = http, {"message": message, "error": {"code": code, "message": message}}


# ---------------------------------------------------------------- settings and spending

def settings():
    found = {}
    for line in ENV.read_text().splitlines() if ENV.exists() else []:
        name, _, value = line.partition("=")
        if value.strip().strip("\"'"):
            found[name.strip()] = value.strip().strip("\"'")
    return found


def read_token():
    token = settings().get("SUBHI_TOKEN")
    if not token:
        token = secrets.token_urlsafe(32)
        with os.fdopen(os.open(ENV, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600), "r+b") as f:
            before = f.read()
            f.write(b"\n" * (before[-1:] not in (b"", b"\n")) + f"SUBHI_TOKEN={token}\n".encode())
        print(f"Made a token for your devices. It is SUBHI_TOKEN in {ENV}", flush=True)
    os.chmod(ENV, 0o600)
    if len(token) < 20:
        sys.exit(f"SUBHI_TOKEN in {ENV} is too short to be safe. Delete that line and start again to get a new one.")
    return token.encode()


def read_budget():
    try:
        budget = float(settings().get("SUBHI_BUDGET", BUDGET))
    except ValueError:
        budget = -1
    if not math.isfinite(budget) or budget < 0:
        sys.exit(f"SUBHI_BUDGET in {ENV} must be a number of dollars, like 1.50")
    return budget


def from_ledger(read):
    """read(entry) for each call there has been, oldest first."""
    found = []
    for line in LEDGER.read_text().splitlines() if LEDGER.exists() else []:
        try:
            found.append(read(json.loads(line)))
        except (ValueError, TypeError, KeyError, AttributeError):
            pass  # a line cut short, for example by the Mac switching off
    return found


def spent_this_month():
    month = time.strftime("%Y-%m")
    return sum(from_ledger(lambda e: e["cost"] + 0 if e["at"].startswith(month) else 0))


def past_calls():
    """The last five, newest first. Field by field, so that nothing else can ever get out this way."""
    return from_ledger(lambda e: {"at": e["at"][:19], "minutes": round(e["minutes"], 1), "questions": round(e["questions"]),
                                  "cost": round(e["cost"], 4)})[:-6:-1]


# ---------------------------------------------------------------- pairing a device

class Pairing:
    """The one code that can be swapped for the token. On the event loop only, so no guess goes uncounted."""
    code, ends, tries = None, 0, 0

    def new(self):
        self.code, self.ends, self.tries = f"{secrets.randbelow(10**6):06}", time.time() + CODE_LASTS, CODE_TRIES
        return self.code

    def use(self, guess):
        if not self.code or time.time() > self.ends:
            self.code = None
            raise Refusal(403, "no_code", "No code is waiting. Make one with \"Add a device\" on a device that is paired, "
                                          "or start Jarvis's service again in the Mac's terminal.")
        right = hmac.compare_digest(guess.encode(), self.code.encode())
        self.tries -= 1
        if right or not self.tries:
            self.code = None
        if not right:
            raise Refusal(403, "wrong_code", "That code is wrong. " + (
                f"Tries left: {self.tries}." if self.tries else "That was the last try, so you need a new code."))


# ---------------------------------------------------------------- the one call there can be

class Jarvis:
    """Runs on the event loop only, one method at a time, so two requests can never start two calls."""

    ready = False  # until the voice is loaded. A call can be asked for before: joining then takes longer

    def __init__(self, budget):
        self.budget, self.task, self.stop, self.closed = budget, None, None, False
        self.status = {"status": "idle", "meet": None, "repo": None, "minutes": 0, "questions": 0, "cost": 0}
        self.id, self.lines = None, []  # what was said on this call: in memory only, and gone when it ends

    def busy(self):
        return self.task is not None and not self.task.done()

    def say(self):
        """The status in one sentence, for a phone to show."""
        s, repo = self.status, self.status["repo"] or {}
        name, wrong = repo.get("name") or "the repo", s.get("error")
        about = {"ready": f"It has read {name}.", "failed": wrong["message"] if wrong else "It has no repo."}.get(
            repo.get("status"), f"It is reading {name}.")
        if s["status"] == "idle":
            return "Jarvis is free." if self.ready else "Jarvis is waking up. You can already send it to a call."
        if s["status"] == "ended":
            return wrong["message"] if wrong and wrong["code"] != "repo_failed" else (
                f"{s.get('ended') or 'The call is over.'} {s['minutes']:g} minutes, "
                f"{s['questions']} question{'s' * (s['questions'] != 1)}, ${s['cost']:.4f}.")
        if self.stop.is_set():
            return "Jarvis is leaving."
        if s["status"] == "joining":
            return f"Jarvis is joining, reading {name}." if repo.get("status") == "reading" else f"Jarvis is joining. {about}"
        if s["status"] == "waiting_for_admission":
            return f"Jarvis is asking to join: let it in. {about}"
        return f"Jarvis is in the call. {about}"

    def now(self, http=200, message=None):
        used = spent_this_month() + (self.status["cost"] if self.busy() else 0)
        return http, {**self.status, "ready": self.ready, "budget": {"used": round(used, 4), "limit": self.budget},
                      "past": past_calls(), "message": message or self.say()}

    def start(self, meet, repo, ref):
        if self.closed:
            raise Refusal(503, "stopping", "Jarvis's service is shutting down.")
        if self.busy():
            if self.stop.is_set():
                raise Refusal(409, "leaving", "Jarvis is just leaving a call. Try again in a few seconds.")
            if self.status["meet"] != meet:
                raise Refusal(409, "busy", "Jarvis is already in another call.")
            return self.now()
        left = self.budget - spent_this_month()
        if left <= 0:
            raise Refusal(402, "budget_reached", f"Jarvis's budget for this month, ${self.budget:g}, is used up.")
        self.status = {"status": "joining", "meet": meet, "repo": self.reading(repo), "minutes": 0, "questions": 0, "cost": 0}
        self.stop, self.changes, self.asked_here = asyncio.Event(), asyncio.Queue(), asyncio.Queue()
        self.id, self.lines = secrets.token_hex(4), collections.deque(maxlen=200)
        self.task = asyncio.create_task(self.run(meet, functools.partial(repos.open_repo, repo, ref), left))
        return self.now(202)

    def reading(self, repo):
        """A name to show until the repo itself gives a better one."""
        self.asked = repo.rstrip("/").rpartition("/")[2].removesuffix(".git") if repo else None
        return {"name": self.asked, "commit": None, "status": "reading"}

    def change(self, repo, ref):
        if not self.busy() or self.stop.is_set():
            raise Refusal(409, "no_call", "Jarvis isn't in a call.")
        self.status = {**self.status, "repo": self.reading(repo)}
        self.changes.put_nowait(functools.partial(repos.open_repo, repo, ref))
        return self.now(202)

    def ask(self, text):
        if self.status["status"] != "in_call" or self.stop.is_set():
            raise Refusal(409, "no_call", "Jarvis isn't in the call right now.")
        self.asked_here.put_nowait(text)
        return self.now(202, "Passed on to Jarvis.")

    def said(self, after):
        lines = [line for line in self.lines if line["n"] > after]
        return 200, {"call": self.id, "lines": lines, "last": self.lines[-1]["n"] if self.lines else 0,
                     "message": f"{len(lines)} new line{'s' * (len(lines) != 1)}."}

    def leave(self):
        if not self.busy():
            return self.now(message="Jarvis isn't in a call.")
        self.stop.set()
        return self.now(202)

    def update(self, status):
        self.status = {"meet": self.status["meet"], **status}
        repo = status.get("repo")
        if repo and repo["status"] == "reading":
            self.status["repo"] = {**repo, "name": self.asked}

    async def run(self, meet, open_repo, budget):
        error, awake, lines = None, None, self.lines

        def on_line(who, text):
            lines.append({"n": lines[-1]["n"] + 1 if lines else 1, "who": who, "text": text})

        try:
            awake = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])  # which also ends if we crash
            done = await call.attend(meet, open_repo, self.update, self.stop, self.changes, budget,
                                     on_line=on_line, asked=self.asked_here)
            self.status = {**self.status, **done}
        except call.CallError as e:
            error = {"code": e.code, "message": e.message}
        except (Exception, SystemExit):
            traceback.print_exc()
            error = {"code": "crashed", "message": "Something went wrong and Jarvis left. The Mac's terminal shows what."}
        finally:
            self.id, self.lines = None, []
            self.status = {**self.status, "status": "ended"} | ({"error": error} if error else {})
            if awake:
                awake.terminate()
                awake.wait()
            entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), **{k: self.status[k] for k in ("minutes", "questions", "cost")}}
            LEDGER.parent.mkdir(exist_ok=True)
            with LEDGER.open("a") as f:
                f.write(json.dumps(entry) + "\n")
            print(self.say(), flush=True)


# ---------------------------------------------------------------- requests

def read_fields(body, needed, optional=()):
    try:
        fields = json.loads(body)
    except (ValueError, RecursionError):
        fields = None
    if not isinstance(fields, dict):
        raise Refusal(400, "bad_request", "The request must be a JSON object, like {\"%s\": \"...\"}." % needed)
    names = " and ".join([needed, *(f"optionally {name}" for name in optional)])
    for name, value in fields.items():
        if name not in (needed, *optional):
            raise Refusal(400, "bad_request", f"I don't know the field {name[:40]!r}. Send {names}.")
        # a phone's share sheet adds line breaks to the link, and nothing else has a reason to
        if value is not None and not (isinstance(value, str) and (name == "meet" or len(value) <= 500 and value.isprintable())):
            raise Refusal(400, "bad_request", f"The field {name!r} must be ordinary text, 500 characters at most.")
    fields = {name: value.strip() for name, value in fields.items() if value and value.strip()}
    if needed not in fields:
        raise Refusal(400, "bad_request", f"The field {needed!r} is missing. Send {names}.")
    return [fields.get(name) for name in (needed, *optional)]


def policy(page):
    """What the page may do: run its own script and style, talk to us, and nothing else."""
    # img-src and manifest-src are only for a phone's home screen: the icon, and the file with the name
    rules = ["default-src 'none'", "connect-src 'self'", "img-src 'self'", "manifest-src 'self'", "font-src 'self'",
             "frame-ancestors 'none'", "base-uri 'none'", "form-action 'none'"]
    for tag, inside in re.findall(rb"<(script|style)>(.*?)</\1>", page, re.S):
        rules.append(f"{tag.decode()}-src 'sha256-{base64.b64encode(hashlib.sha256(inside).digest()).decode()}'")
    return "; ".join(rules)


class Web(BaseHTTPRequestHandler):
    token = jarvis = pairing = loop = None  # set by serve()
    timeout = 10  # seconds a client may keep us waiting
    server_version, sys_version = "Jarvis", ""

    def on_loop(self, act, *args):
        async def run():
            return act(*args)
        return asyncio.run_coroutine_threadsafe(run(), self.loop).result(10)

    def check_sender(self):
        """Is this one of our own names, and if a web page is asking, is it our page? Before anything else is looked at."""
        host, site = self.headers.get("Host", "").lower(), self.headers.get("Sec-Fetch-Site", "same-origin")
        ours = f"{'https' if host.partition(':')[0].endswith('.ts.net') else 'http'}://{host}"
        if self.command == "GET" and self.path in FILES:  # typed, or a link followed: it only gets them the empty page
            heads = self.headers.get("Sec-Fetch-Mode"), self.headers.get("Sec-Fetch-Dest")
            site = "same-origin" if site == "none" or heads == ("navigate", "document") else site
        if not OURS.fullmatch(host) or self.headers.get("Origin", ours) != ours or site != "same-origin":
            raise Refusal(403, "forbidden", "Requests from other web pages are not accepted.")

    def check_token(self):
        kind, _, token = self.headers.get("Authorization", "").partition(" ")
        if not hmac.compare_digest(token.strip().encode("utf-8", "replace"), self.token) or kind.lower() != "bearer":
            raise Refusal(401, "unauthorized", "The token is missing or wrong. It is SUBHI_TOKEN in the Mac's .env file.")

    def read_body(self):
        """The body, or a Refusal to raise once the token has been checked. Left unread, it would cut our reply off."""
        size = self.headers.get("Content-Length", "0")
        if "Transfer-Encoding" in self.headers or not re.fullmatch(r"[0-9]{1,15}", size):
            return Refusal(411, "bad_request", "The request must say how long it is.")
        if int(size) > BIGGEST:
            left = min(int(size), 100 * BIGGEST)
            while left > 0 and (got := self.rfile.read(min(left, 65536))):
                left -= len(got)
            return Refusal(413, "too_big", "That request is too big.")
        return self.rfile.read(int(size))

    def route(self, body, query):
        does = f"{self.command} {self.path}"
        if does != "POST /pair":
            self.check_token()
        if isinstance(body, Refusal):
            raise body
        if does == "POST /pair":
            self.on_loop(self.pairing.use, *read_fields(body, "code"))
            return 200, {"token": self.token.decode(), "message": "This device is paired."}
        if does == "POST /pair/new":
            code = self.on_loop(self.pairing.new)
            return 200, {"code": code, "message": f"Type {code} on the other device. It works once, for 10 minutes."}
        if does == "GET /repos":
            names = repos.saved()
            return 200, {"repos": names, "message": f"{len(names)} saved repo{'s' * (len(names) != 1)}."}
        if does == "GET /call":
            return self.on_loop(self.jarvis.now)
        if does == "DELETE /call":
            return self.on_loop(self.jarvis.leave)
        if does == "PATCH /call":
            return self.on_loop(self.jarvis.change, *read_fields(body, "repo", ["ref"]))
        if does == "POST /call":
            text, repo, ref = read_fields(body, "meet", ["repo", "ref"])
            link = call.meet_link(text)
            if not link:
                raise Refusal(400, "bad_link", "I need one Google Meet link, like https://meet.google.com/abc-defg-hij")
            return self.on_loop(self.jarvis.start, link, repo, ref)
        if does == "GET /call/lines":
            after = urllib.parse.parse_qs(query).get("after", ["0"])[-1]
            if not re.fullmatch(r"[0-9]{1,15}", after):
                raise Refusal(400, "bad_request", "'after' must be the number of a line.")
            return self.on_loop(self.jarvis.said, int(after))
        if does == "POST /call/ask":
            return self.on_loop(self.jarvis.ask, *read_fields(body, "text"))
        if self.path in (*FILES, "/pair", "/pair/new", "/repos", "/call", "/call/lines", "/call/ask"):
            raise Refusal(405, "not_allowed", f"{self.path} doesn't take {self.command}.")
        raise Refusal(404, "not_found", "There is nothing at this address.")

    def answer(self):
        try:
            http, reply = self.decide(self.read_body())
            self.reply(http, reply)
            if self.command != "GET" and http not in (401, 403):
                print(f"{self.command}: {http}", flush=True)
        except OSError:
            self.close_connection = True  # the client went away or was too slow

    def decide(self, body):
        try:
            self.path, _, query = self.path.partition("?")
            self.check_sender()
            if self.command == "GET" and self.path in FILES:
                return 200, (HERE / FILES[self.path][0]).read_bytes()
            return self.route(body, query)
        except Refusal as e:
            return e.http, e.reply
        except repos.RepoError as e:
            return 500, Refusal(500, "repo_failed", str(e)).reply
        except Exception:
            traceback.print_exc()
            return 500, Refusal(500, "internal", "Something went wrong. The Mac's terminal shows what.").reply

    do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = do_HEAD = do_OPTIONS = answer

    def reply(self, http, reply):
        file = isinstance(reply, bytes)
        body = reply if file else json.dumps(reply).encode()
        self.send_response(http)
        for name, value in {"Content-Type": FILES[self.path][1] if file else "application/json",
                            "Content-Length": len(body), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                            "Referrer-Policy": "no-referrer", "Content-Security-Policy": policy(body if file else b"")}.items():
            self.send_header(name, value)
        if http == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        """For what the standard library refuses by itself, which would be a web page otherwise."""
        self.close_connection = True
        self.reply(code, Refusal(code, "bad_request", "That is not a request I understand.").reply)

    def log_message(self, *_):
        pass  # a request can have anything in it, a mistyped token too


async def serve(port=PORT, show=None):
    """Until Ctrl+C. show(address) is called at once, to open the page: its address has a code to pair with in it."""
    token, budget = read_token(), read_budget()
    brain.key()  # stops here if there is none
    ThreadingHTTPServer.request_queue_size = 50  # it drops connections beyond 5 at once otherwise
    try:
        web = ThreadingHTTPServer(("127.0.0.1", port), Web)
    except OSError as e:
        sys.exit(f"Can't listen on port {port}: {e.strerror}. Is Jarvis's service already running?")
    quit = asyncio.Event()
    call.on_quit(quit)
    call.SHOW_WORDS = sys.stdout.isatty()  # never into a log file
    jarvis = Jarvis(budget)
    Web.token, Web.jarvis, Web.pairing, Web.loop = token, jarvis, Pairing(), asyncio.get_running_loop()
    threading.Thread(target=web.serve_forever, args=(0.1,), daemon=True).start()
    waking = asyncio.create_task(ready())  # 10 s, or a minute on a busy Mac: the page needn't wait for it
    try:
        print(f"getting ready, but the page is there already: http://127.0.0.1:{port}", flush=True)
        person = sys.stdout.isatty()  # a code must never go into a log file
        code = Web.pairing.new() if show or person else None
        if person:
            print(f"Open http://127.0.0.1:{port} here, or your Tailscale address on a phone. If it asks for a code, "
                  f"type {code}. That works once, for 10 minutes.", flush=True)
        if show:
            await asyncio.to_thread(show, f"http://127.0.0.1:{port}/#code={code}")
        if await call.unless(quit, waking):  # if it failed, that ends the service here
            jarvis.ready = True
            print(f"ready on http://127.0.0.1:{port}, ${spent_this_month():.2f} of ${budget:g} used this month", flush=True)
            await quit.wait()
        jarvis.closed = True
        if jarvis.busy():
            print("leaving the call", flush=True)
            jarvis.leave()
            await asyncio.wait([jarvis.task])
    finally:
        jarvis.closed = True
        web.shutdown()
        web.server_close()
        if jarvis.busy():  # a second Ctrl+C, or it couldn't get ready: no goodbyes, but still no browser left behind
            jarvis.task.cancel()
            await asyncio.wait([jarvis.task])
    if not jarvis.ready:
        sys.stdout.flush()
        os._exit(0)  # nothing can interrupt the thread that loads the voice, and Python would wait for it


async def ready():
    await call.get_ready()
    return True


if __name__ == "__main__":
    if len(sys.argv) > 2 or not all(re.fullmatch(r"[0-9]{1,5}", a) and 0 < int(a) < 65536 for a in sys.argv[1:]):
        sys.exit(__doc__)
    try:
        asyncio.run(serve(*map(int, sys.argv[1:])))
    except (KeyboardInterrupt, asyncio.CancelledError):
        sys.exit("Stopped.")
