"""Brings Subhi into a call when asked over HTTP, so that a phone can do it. The requests are in docs/plan-remote.md.

  python server.py [port]        8787 unless given. Ctrl+C makes Subhi leave, then stops

It listens on this Mac only: `tailscale serve` is what lets the Host's own devices reach it. Every request needs the
token in .env, made here the first time. SUBHI_BUDGET, also in .env, is the most a month may cost in dollars."""
import asyncio, functools, hmac, json, math, os, re, secrets, subprocess, sys, threading, time, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import brain, call, repos

HERE = Path(__file__).resolve().parent
ENV = HERE / ".env"
LEDGER = HERE / "build/calls.jsonl"  # when, minutes, questions and cost of each call, and nothing about what was said
PORT = 8787  # not 8765: that is where TraceWeave shows its results page
BUDGET = 1.0
BIGGEST = 10_000  # bytes in a request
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


def spent_this_month():
    total, month = 0, time.strftime("%Y-%m")
    for line in LEDGER.read_text().splitlines() if LEDGER.exists() else []:
        try:
            entry = json.loads(line)
            total += entry["cost"] if entry["at"].startswith(month) else 0
        except (ValueError, TypeError, KeyError, AttributeError):
            pass  # a line cut short, for example by the Mac switching off
    return total


# ---------------------------------------------------------------- the one call there can be

class Subhi:
    """Runs on the event loop only, one method at a time, so two requests can never start two calls."""

    def __init__(self, budget):
        self.budget, self.task, self.stop, self.closed = budget, None, None, False
        self.status = {"status": "idle", "meet": None, "repo": None, "minutes": 0, "questions": 0, "cost": 0}

    def busy(self):
        return self.task is not None and not self.task.done()

    def say(self):
        """The status in one sentence, for a phone to show."""
        s, repo = self.status, self.status["repo"] or {}
        name, wrong = repo.get("name") or "the repo", s.get("error")
        about = {"ready": f"It has read {name}.", "failed": wrong["message"] if wrong else "It has no repo."}.get(
            repo.get("status"), f"It is reading {name}.")
        if s["status"] == "idle":
            return "Subhi is free."
        if s["status"] == "ended":
            return wrong["message"] if wrong and wrong["code"] != "repo_failed" else (
                f"{s.get('ended') or 'The call is over.'} {s['minutes']:g} minutes, "
                f"{s['questions']} question{'s' * (s['questions'] != 1)}, ${s['cost']:.4f}.")
        if self.stop.is_set():
            return "Subhi is leaving."
        if s["status"] == "joining":
            return f"Subhi is joining, reading {name}." if repo.get("status") == "reading" else f"Subhi is joining. {about}"
        if s["status"] == "waiting_for_admission":
            return f"Subhi is asking to join: let it in. {about}"
        return f"Subhi is in the call. {about}"

    def now(self, http=200, message=None):
        return http, {**self.status, "message": message or self.say()}

    def start(self, meet, repo, ref):
        if self.closed:
            raise Refusal(503, "stopping", "Subhi's service is shutting down.")
        if self.busy():
            if self.stop.is_set():
                raise Refusal(409, "leaving", "Subhi is just leaving a call. Try again in a few seconds.")
            if self.status["meet"] != meet:
                raise Refusal(409, "busy", "Subhi is already in another call.")
            return self.now()
        left = self.budget - spent_this_month()
        if left <= 0:
            raise Refusal(402, "budget_reached", f"Subhi's budget for this month, ${self.budget:g}, is used up.")
        self.status = {"status": "joining", "meet": meet, "repo": self.reading(repo), "minutes": 0, "questions": 0, "cost": 0}
        self.stop, self.changes = asyncio.Event(), asyncio.Queue()
        self.task = asyncio.create_task(self.run(meet, functools.partial(repos.open_repo, repo, ref), left))
        return self.now(202)

    def reading(self, repo):
        """A name to show until the repo itself gives a better one."""
        self.asked = repo.rstrip("/").rpartition("/")[2].removesuffix(".git") if repo else None
        return {"name": self.asked, "commit": None, "status": "reading"}

    def change(self, repo, ref):
        if not self.busy() or self.stop.is_set():
            raise Refusal(409, "no_call", "Subhi isn't in a call.")
        self.status = {**self.status, "repo": self.reading(repo)}
        self.changes.put_nowait(functools.partial(repos.open_repo, repo, ref))
        return self.now(202)

    def leave(self):
        if not self.busy():
            return self.now(message="Subhi isn't in a call.")
        self.stop.set()
        return self.now(202)

    def update(self, status):
        self.status = {"meet": self.status["meet"], **status}
        repo = status.get("repo")
        if repo and repo["status"] == "reading":
            self.status["repo"] = {**repo, "name": self.asked}

    async def run(self, meet, open_repo, budget):
        error, awake = None, None
        try:
            awake = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])  # which also ends if we crash
            done = await call.attend(meet, open_repo, self.update, self.stop, self.changes, budget)
            self.status = {**self.status, **done}
        except call.CallError as e:
            error = {"code": e.code, "message": e.message}
        except (Exception, SystemExit):
            traceback.print_exc()
            error = {"code": "crashed", "message": "Something went wrong and Subhi left. The Mac's terminal shows what."}
        finally:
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
            raise Refusal(400, "bad_request", f"The field {name!r} must be ordinary text.")
    fields = {name: value.strip() for name, value in fields.items() if value and value.strip()}
    if needed not in fields:
        raise Refusal(400, "bad_request", f"The field {needed!r} is missing. Send {names}.")
    return [fields.get(name) for name in (needed, *optional)]


class Web(BaseHTTPRequestHandler):
    token = subhi = loop = None  # set by serve()
    timeout = 10  # seconds a client may keep us waiting
    server_version, sys_version = "Subhi", ""

    def on_loop(self, act, *args):
        async def run():
            return act(*args)
        return asyncio.run_coroutine_threadsafe(run(), self.loop).result(10)

    def check(self):
        """Is this the Host? Before anything else is looked at."""
        if not OURS.fullmatch(self.headers.get("Host", "")) or "Origin" in self.headers or "Sec-Fetch-Site" in self.headers:
            raise Refusal(403, "forbidden", "Requests from web pages are not accepted.")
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

    def route(self, body):
        if self.path == "/repos":
            if self.command == "GET":
                names = repos.saved()
                return 200, {"repos": names, "message": f"{len(names)} saved repo{'s' * (len(names) != 1)}."}
        elif self.path != "/call":
            raise Refusal(404, "not_found", "There is only /call and /repos here.")
        elif self.command == "GET":
            return self.on_loop(self.subhi.now)
        elif self.command == "DELETE":
            return self.on_loop(self.subhi.leave)
        elif self.command == "PATCH":
            return self.on_loop(self.subhi.change, *read_fields(body, "repo", ["ref"]))
        elif self.command == "POST":
            text, repo, ref = read_fields(body, "meet", ["repo", "ref"])
            link = call.meet_link(text)
            if not link:
                raise Refusal(400, "bad_link", "I need one Google Meet link, like https://meet.google.com/abc-defg-hij")
            return self.on_loop(self.subhi.start, link, repo, ref)
        raise Refusal(405, "not_allowed", f"{self.path} doesn't take {self.command}.")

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
            self.check()
            if isinstance(body, Refusal):
                raise body
            return self.route(body)
        except Refusal as e:
            return e.http, e.reply
        except repos.RepoError as e:
            return 500, Refusal(500, "repo_failed", str(e)).reply
        except Exception:
            traceback.print_exc()
            return 500, Refusal(500, "internal", "Something went wrong. The Mac's terminal shows what.").reply

    do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = do_HEAD = do_OPTIONS = answer

    def reply(self, http, reply):
        body = json.dumps(reply).encode()
        self.send_response(http)
        for name, value in {"Content-Type": "application/json", "Content-Length": len(body), "Cache-Control": "no-store",
                            "X-Content-Type-Options": "nosniff"}.items():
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


async def serve(port=PORT):
    token, budget = read_token(), read_budget()
    brain.key()  # stops here if there is none
    ThreadingHTTPServer.request_queue_size = 50  # it drops connections beyond 5 at once otherwise
    try:
        web = ThreadingHTTPServer(("127.0.0.1", port), Web)
    except OSError as e:
        sys.exit(f"Can't listen on port {port}: {e.strerror}. Is Subhi's service already running?")
    quit = asyncio.Event()
    call.on_quit(quit)
    call.SHOW_WORDS = sys.stdout.isatty()  # never into a log file
    subhi = Subhi(budget)
    try:
        print("getting ready", flush=True)
        if await call.unless(quit, ready()):
            Web.token, Web.subhi, Web.loop = token, subhi, asyncio.get_running_loop()
            threading.Thread(target=web.serve_forever, args=(0.1,), daemon=True).start()
            print(f"ready on http://127.0.0.1:{port}, ${spent_this_month():.2f} of ${budget:g} used this month", flush=True)
            await quit.wait()
            subhi.closed = True
            if subhi.busy():
                print("leaving the call", flush=True)
                subhi.leave()
                await asyncio.wait([subhi.task])
            await asyncio.to_thread(web.shutdown)
    finally:
        web.server_close()
        if subhi.busy():  # a second Ctrl+C: no goodbyes, but still no browser left behind
            subhi.task.cancel()
            await asyncio.wait([subhi.task])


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
