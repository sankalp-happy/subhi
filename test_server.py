"""The service that brings Subhi into calls, with a stand-in for the call itself: free, offline, and nowhere near the real
.env, ledger, browser or repos. For the real thing see test_call.py."""
import asyncio, atexit, contextlib, http.client, io, json, os, shutil, signal, socket, subprocess, sys, tempfile, threading, time
from pathlib import Path

import brain, call, repos, server

LINK, OTHER = "https://meet.google.com/abc-defg-hij", "https://meet.google.com/xyz-abcd-efg"
DATA = Path(tempfile.mkdtemp())
KEY = "sk-or-not-a-real-key"
calls = []  # one list per call the stand-in was asked for: what happened in it


def spare_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ready_status(name):
    return {"status": "in_call", "repo": {"name": name, "commit": "abc123", "status": "ready"}, "minutes": 1, "questions": 2, "cost": 0.01}


async def attend(url, open_repo, on_status=None, stop=None, changes=None, budget=None):
    """What server.py needs from call.attend, without a browser. The repo asked for says how it goes."""
    spec, ref = open_repo.args
    calls.append(["in", url, spec, ref, budget])
    on_status({"status": "joining", "repo": {"name": None, "commit": None, "status": "reading"}, "minutes": 0, "questions": 0, "cost": 0})
    await asyncio.sleep(0.1)
    try:
        if spec == "crash":
            raise RuntimeError(f"secret detail {KEY}")
        if spec == "exit":
            raise SystemExit("secret detail")
        if spec == "refused":
            raise call.CallError("not_admitted", "Nobody let Subhi into the call within 5 minutes.")
        on_status(ready_status(spec))
        if spec == "costly":
            on_status({**ready_status(spec), "cost": 5})
            return {"minutes": 1, "questions": 2, "cost": 5, "ended": "This month's budget was used up."}
        while not stop.is_set():
            if not changes.empty():
                on_status(ready_status(changes.get_nowait().args[0]))
            await asyncio.sleep(0.01)
        return {"minutes": 1, "questions": 2, "cost": 0.01, "ended": "Subhi was told to leave."}
    finally:
        await asyncio.sleep(0.1)  # closing a browser takes a moment
        calls[-1].append("out")


async def no_wait():
    pass


call.attend, call.get_ready = attend, no_wait
brain.key = lambda: KEY
server.ENV, server.LEDGER = DATA / ".env", DATA / "build/calls.jsonl"
repos.SAVED, repos.LAST = DATA / "repos.json", DATA / "last_repo.json"


# ---------------------------------------------------------------- the client

def raw(data, wait=5):
    """Send bytes as they are, and return what comes back."""
    with socket.create_connection(("127.0.0.1", PORT), wait) as s:
        s.sendall(data)
        got = b""
        while bit := s.recv(65536):
            got += bit
    return got.decode()


def ask(method, path="/call", body=None, headers={}, token=None):
    """(status code, reply). body may be bytes, to send something that isn't JSON."""
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
    heads = {"Authorization": f"Bearer {TOKEN if token is None else token}", **headers}
    c.request(method, path, body if body is None or isinstance(body, bytes) else json.dumps(body),
              {k: v for k, v in heads.items() if v is not None})
    r = c.getresponse()
    text = r.read().decode()
    c.close()
    assert r.headers["Content-Type"] == "application/json" and "Traceback" not in text and TOKEN not in text and KEY not in text, text
    reply = json.loads(text) if text else {}
    if method != "HEAD":
        assert reply["message"], reply
        assert ("error" in reply) or r.status < 400, reply
    return r.status, reply


def until(want, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        reply = ask("GET")[1]
        if reply["status"] == want:
            return reply
        time.sleep(0.02)
    raise AssertionError(f"never {want}: {reply}")


def expect(http, *args, code=None, **kw):
    got, reply = ask(*args, **kw)
    assert got == http and (code is None or reply["error"]["code"] == code), (args, kw, got, reply)
    return reply


# ---------------------------------------------------------------- the checks, in order

def test_token():
    for bad in ("", "x", TOKEN[:-1], TOKEN + "x", TOKEN.lower(), "é"):
        for method, path in (("GET", "/call"), ("POST", "/call"), ("PATCH", "/call"), ("DELETE", "/call"), ("GET", "/repos"),
                             ("GET", "/nothing"), ("OPTIONS", "/call"), ("PUT", "/call")):
            expect(401, method, path, {"meet": LINK} if method == "POST" else None, token=bad, code="unauthorized")
    expect(401, "GET", headers={"Authorization": None})
    expect(401, "GET", headers={"Authorization": f"Basic {TOKEN}"})
    expect(401, "GET", headers={"Authorization": TOKEN})
    expect(200, "GET", headers={"Authorization": f"bearer {TOKEN}"})
    assert not calls


def test_web_pages():
    for bad in ({"Host": "evil.com"}, {"Host": "localhost.evil.com"}, {"Host": "evil.com:8787"}, {"Host": "ts.net.evil.com"},
                {"Host": "evilts.net"}, {"Host": ""}, {"Host": "127.0.0.1@evil.com"}, {"Origin": "https://evil.com"},
                {"Origin": "null"}, {"Origin": "http://localhost:8787"}, {"Sec-Fetch-Site": "cross-site"}):
        expect(403, "GET", headers=bad, code="forbidden")
    for good in ("localhost", "127.0.0.1", f"localhost:{PORT}", "my-mac.tail1234.ts.net", "My-Mac.tail1234.ts.net:443"):
        expect(200, "GET", headers={"Host": good})
    assert " 403 " in raw(f"GET /call HTTP/1.0\r\nAuthorization: Bearer {TOKEN}\r\n\r\n".encode())


def test_requests():
    assert expect(200, "GET")["status"] == "idle"
    expect(404, "GET", "/", code="not_found")
    expect(404, "GET", "/call/../.env", code="not_found")
    expect(404, "GET", "/call?token=x", code="not_found")
    expect(405, "PUT", code="not_allowed")
    expect(405, "POST", "/repos", {}, code="not_allowed")
    assert ask("HEAD")[0] == 405
    for body in (b"", b"{", b"[]", b"null", b'"x"', b"\xff\xfe", b"[" * 9000, {}, {"meet": ""}, {"meet": None}, {"meet": 5},
                 {"meet": [LINK]}, {"meet": LINK, "repo": 5}, {"meet": LINK, "repo": {"path": "/"}}, {"meet": LINK, "repo": "a\nb"},
                 {"meet": LINK, "repo": "a" * 501}, {"meet": LINK, "ref": "\ud800"}):
        expect(400, "POST", body=body, code="bad_request")
    reply = expect(400, "POST", body={"meet": LINK, "profile": "/etc"}, code="bad_request")
    assert "'profile'" in reply["message"] and "meet" in reply["message"], reply
    expect(413, "POST", body={"meet": LINK, "repo": "a" * 20_000}, code="too_big")
    start = f"POST /call HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {TOKEN}\r\n"
    assert " 411 " in raw(f"{start}Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n".encode())
    assert " 411 " in raw(f"{start}Content-Length: -1\r\n\r\n".encode())
    for junk in (b"\x16\x03\x01\x02\x00\r\n\r\n", b"JUNK /call HTTP/1.1\r\n\r\n", b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\n\r\n"):
        reply = raw(junk)
        assert "<html" not in reply.lower() and "Python" not in reply, reply
    assert not calls


def test_links():
    for bad in ("abc-defg-hij", "https://meet.google.com/", "http://meet.google.com/abc-defg-hij", "https://meet.google.com/new",
                "https://meet.google.com.evil.com/abc-defg-hij", "https://meet.google.com@evil.com/abc-defg-hij",
                "https://evilmeet.google.com/abc-defg-hij", "https://meet.google.com:81/abc-defg-hij", "file:///etc/passwd",
                "https://meet.google.com/abc-defg-hijk", "https://meet.google.com/lookup/abc-defg-hij", f"{LINK} or {OTHER}",
                "https://zoom.us/j/123", "https://meet.google.com/äbc-defg-hij"):
        assert call.meet_link(bad) is None, bad
        expect(400, "POST", body={"meet": bad}, code="bad_link")
    for good in (LINK, f"{LINK}?authuser=0&hs=122", f"{LINK}/", LINK.replace("abc", "ABC"), f"{LINK} {LINK}?pli=1",
                 f"To join the meeting on Google Meet, click this link:\n{LINK}\n\nOr open Meet and enter this code: abc-defg-hij"):
        assert call.meet_link(good) == LINK, good
    assert not calls


def test_one_call():
    expect(409, "PATCH", body={"repo": "b"}, code="no_call")
    expect(200, "DELETE")
    began = time.monotonic()
    reply = expect(202, "POST", body={"meet": f"Join: {LINK}?hs=1", "repo": "traceweave", "ref": "main"})
    assert time.monotonic() - began < 1
    assert reply["status"] == "joining" and reply["meet"] == LINK and reply["repo"] == {
        "name": "traceweave", "commit": None, "status": "reading"}, reply
    assert reply["message"] == "Subhi is joining, reading traceweave.", reply
    assert expect(200, "POST", body={"meet": LINK})["status"] == "joining"
    expect(409, "POST", body={"meet": OTHER}, code="busy")
    reply = until("in_call")
    assert reply["repo"]["status"] == "ready" and reply["questions"] == 2 and "traceweave" in reply["message"], reply
    expect(400, "PATCH", body={"ref": "main"}, code="bad_request")
    reply = expect(202, "PATCH", body={"repo": "https://github.com/pallets/click.git"})
    assert reply["repo"] == {"name": "click", "commit": None, "status": "reading"}, reply
    time.sleep(0.1)
    assert ask("GET")[1]["repo"]["status"] == "ready"
    assert expect(202, "DELETE")["message"] == "Subhi is leaving."
    expect(409, "POST", body={"meet": LINK}, code="leaving")
    reply = until("ended")
    assert reply["ended"] == "Subhi was told to leave." and reply["cost"] == 0.01 and reply["meet"] == LINK, reply
    assert calls == [["in", LINK, "traceweave", "main", 1.0, "out"]], calls


def test_races():
    for _ in range(5):
        before, got = len(calls), []
        gate = threading.Barrier(12)

        def post(link):
            gate.wait()
            got.append(ask("POST", body={"meet": link})[0])

        threads = [threading.Thread(target=post, args=[LINK if n % 2 else OTHER]) for n in range(12)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert sorted(got) == [200] * 5 + [202] + [409] * 6 and len(calls) == before + 1, got
        ask("DELETE")
        until("ended")


def test_failures():
    for spec, code in (("crash", "crashed"), ("exit", "crashed"), ("refused", "not_admitted")):
        expect(202, "POST", body={"meet": LINK, "repo": spec})
        reply = until("ended")
        assert reply["error"]["code"] == code and "secret" not in json.dumps(reply), reply
    assert reply["message"] == "Nobody let Subhi into the call within 5 minutes."
    expect(202, "POST", body={"meet": LINK, "repo": "fine"})  # ready for the next, and the old error is gone
    assert "error" not in until("in_call")
    ask("DELETE")
    until("ended")


def test_repos():
    assert expect(200, "GET", "/repos")["repos"] == []
    repos.SAVED.write_text('{"a": "~/a", "b": {"path": "~/b"}}')
    assert expect(200, "GET", "/repos")["repos"] == ["a", "b"]
    repos.SAVED.write_text("{")
    expect(500, "GET", "/repos", code="repo_failed")
    repos.SAVED.unlink()


def awake():
    return subprocess.run(["pgrep", "-P", str(os.getpid()), "caffeinate"], capture_output=True, text=True).stdout.split()


def test_ten_calls():
    threads, files = threading.active_count(), len(os.listdir("/dev/fd"))
    for _ in range(10):
        expect(202, "POST", body={"meet": LINK})
        until("in_call")
        assert len(awake()) == 1  # only during a call
        ask("DELETE")
        until("ended")
    time.sleep(0.2)
    assert not awake() and threading.active_count() <= threads + 1 and len(os.listdir("/dev/fd")) <= files + 1


def test_budget():
    entries = [json.loads(line) for line in server.LEDGER.read_text().splitlines()]
    assert len(entries) == len(calls) and all(set(e) == {"at", "minutes", "questions", "cost"} for e in entries), entries
    before = server.LEDGER.read_text()
    server.LEDGER.write_text('{"at": "2020-01-01T00:00:00", "cost": 99}\nnot json\n[]\n{"at": "20')
    assert server.spent_this_month() == 0  # another month, and lines that got damaged
    server.LEDGER.write_text(before)
    expect(202, "POST", body={"meet": LINK, "repo": "costly"})
    assert "budget" in until("ended")["message"]
    count = len(calls)
    assert "$1" in expect(402, "POST", body={"meet": LINK}, code="budget_reached")["message"]
    assert len(calls) == count
    expect(200, "GET")


def test_settings():
    env = server.ENV
    text, mode = env.read_text(), env.stat().st_mode & 0o777
    assert text.startswith(f"OPENROUTER_KEY={KEY}\nSUBHI_TOKEN=") and mode == 0o600, "the key's line had no line break after it"
    assert server.read_token().decode() == TOKEN and env.read_text() == text  # not made twice
    env.write_text("SUBHI_TOKEN=short\n")
    for bad in (server.read_token, server.read_budget):
        env.write_text("SUBHI_TOKEN=short\nSUBHI_BUDGET=nan\n")
        try:
            bad()
            raise AssertionError(bad)
        except SystemExit as e:
            assert "short\n" not in str(e)
    env.write_text("SUBHI_BUDGET='2.5'\n")
    assert server.read_budget() == 2.5
    env.unlink()
    with contextlib.redirect_stdout(io.StringIO()) as out:
        made = server.read_token().decode()
    assert made not in out.getvalue() and env.stat().st_mode & 0o777 == 0o600
    env.write_text(text)


def test_profile():
    """A second Subhi, or a browser left open, must be noticed. On a folder of its own, not the real profile."""
    folder = DATA / "profile"
    with call.only_one(folder):
        try:
            with call.only_one(folder):
                raise AssertionError("two at once")
        except call.CallError as e:
            assert "already running" in e.message
    browser = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", f"--user-data-dir={folder}"])
    try:
        (folder / "SingletonLock").symlink_to(f"some-mac.local-{browser.pid}")
        with call.only_one(folder):
            raise AssertionError("over a running browser")
    except call.CallError as e:
        assert "still open" in e.message
    finally:
        browser.kill()
        browser.wait()
    with call.only_one(folder):  # that browser has ended, so its lock means nothing
        assert not (folder / "SingletonLock").is_symlink()


def test_stopping():
    """The service as its own process: Ctrl+C or SIGTERM in a call leaves it first, and nothing secret is printed."""
    global PORT
    for sign in signal.SIGINT, signal.SIGTERM:
        PORT = spare_port()
        p = subprocess.Popen([sys.executable, __file__, str(DATA), str(PORT)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            for _ in range(100):
                time.sleep(0.1)
                with contextlib.suppress(OSError):
                    ask("GET")
                    break
            expect(202, "POST", body={"meet": LINK, "repo": "crash"})
            until("ended")
            expect(202, "POST", body={"meet": LINK, "repo": "x"})
            until("in_call")
            ask("GET", token="wrong-" + TOKEN[:9])
            twin = subprocess.run([sys.executable, __file__, str(DATA), str(PORT)], capture_output=True, text=True)
            assert twin.returncode == 1 and "already running" in twin.stderr, twin
            p.send_signal(sign)
            out, _ = p.communicate(timeout=10)
        finally:
            p.kill()
        assert p.returncode == 0 and "leaving the call" in out and "Subhi was told to leave." in out, (p.returncode, out)
        assert TOKEN not in out and TOKEN[:9] not in out, "a token was printed"


async def main():
    global PORT, TOKEN
    PORT = spare_port()
    server.ENV.write_text(f"OPENROUTER_KEY={KEY}")
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        service = asyncio.create_task(server.serve(PORT))
        while "ready on" not in out.getvalue():
            await asyncio.sleep(0.01)
            assert not service.done(), service.result()
    TOKEN = server.settings()["SUBHI_TOKEN"]
    for test in (test_token, test_web_pages, test_requests, test_links, test_one_call, test_races, test_failures, test_repos,
                 test_ten_calls, test_budget, test_settings, test_profile):
        began = time.monotonic()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            await asyncio.to_thread(test)
        print(f"ok  {test.__name__}  {time.monotonic() - began:.1f} s", flush=True)
    os.kill(os.getpid(), signal.SIGTERM)
    await service
    assert TOKEN not in out.getvalue(), "the token was printed"
    assert "Traceback" in out.getvalue(), "a crash should be explained in the terminal"
    await asyncio.to_thread(test_stopping)
    print("ok  test_stopping")


if len(sys.argv) == 3:  # test_stopping's own service, with the same stand-ins
    DATA = Path(sys.argv[1])
    server.ENV, server.LEDGER = DATA / ".env", DATA / "service.jsonl"
    asyncio.run(server.serve(int(sys.argv[2])))
else:
    atexit.register(shutil.rmtree, DATA, ignore_errors=True)
    asyncio.run(main())
    print("PASS")
