"""The service that brings Subhi into calls, with a stand-in for the call itself: free, offline, and nowhere near the real
.env, ledger, browser or repos. For the real thing see test_call.py."""
import asyncio, atexit, contextlib, http.client, io, json, os, pty, re, shutil, signal, socket, subprocess, sys, tempfile
import threading, time
from pathlib import Path

from playwright.sync_api import sync_playwright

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


async def attend(url, open_repo, on_status=None, stop=None, changes=None, budget=None, on_line=None, asked=None):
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
        on_line("heard", f"<i>Hello</i> from {spec}")
        if spec == "costly":
            on_status({**ready_status(spec), "cost": 5})
            return {"minutes": 1, "questions": 2, "cost": 5, "ended": "This month's budget was used up."}
        while not stop.is_set():
            if not changes.empty():
                on_status(ready_status(changes.get_nowait().args[0]))
            if not asked.empty():
                on_line("asked", asked.get_nowait())
                on_line("looked", "looked up search 'it'")
                on_line("subhi", "It does.")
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
    assert r.headers["Content-Type"] == "application/json" and "Traceback" not in text and KEY not in text, text
    assert TOKEN not in text or path == "/pair" and r.status == 200, text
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
                             ("GET", "/nothing"), ("OPTIONS", "/call"), ("PUT", "/call"), ("GET", "/call/lines"), ("POST", "/call/ask"),
                             ("POST", "/pair/new"), ("GET", "/pair"), ("POST", "/"), ("GET", f"/call?token={TOKEN}")):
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
    # our own page may ask, under whichever name it was opened, and no other page
    own, mac = {"Sec-Fetch-Site": "same-origin"}, "my-mac.tail1234.ts.net"
    for host, origin, http in ((f"127.0.0.1:{PORT}", f"http://127.0.0.1:{PORT}", 200),
                               (f"localhost:{PORT}", f"http://localhost:{PORT}", 200),
                               (mac, f"https://{mac}", 200), (f"{mac}:8443", f"https://{mac}:8443", 200),
                               (mac, f"http://{mac}", 403), (mac, "https://other.tail1234.ts.net", 403),
                               (mac, f"https://{mac}:444", 403),
                               (f"localhost:{PORT}", "http://localhost:3000", 403),
                               (f"localhost:{PORT}", f"https://localhost:{PORT}", 403),
                               ("evil.com", "http://evil.com", 403), (mac, "", 403)):
        expect(http, "GET", headers={"Host": host, "Origin": origin, **own})
        wrong = ask("POST", "/pair", {"code": "x"}, {"Host": host, "Origin": origin})[1]["error"]["code"]
        assert (http == 403) == (wrong == "forbidden"), (host, origin, wrong)
    for site in "cross-site", "same-site", "none":
        heads = {"Sec-Fetch-Site": site, "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
        expect(403, "GET", headers=heads, code="forbidden")


def get_page(path="/", **heads):
    heads = {"Host": "localhost", **{name.replace("_", "-"): value for name, value in heads.items()}}
    return raw(f"GET {path} HTTP/1.1\r\n{''.join(f'{k}: {v}' + chr(13) + chr(10) for k, v in heads.items())}\r\n".encode())


def test_page():
    for heads in ({}, {"Sec_Fetch_Site": "none"}, {"Sec_Fetch_Site": "same-origin"}, {"Host": "my-mac.tail1234.ts.net"},
                  {"Sec_Fetch_Site": "cross-site", "Sec_Fetch_Mode": "navigate", "Sec_Fetch_Dest": "document"}):
        heads, _, page = get_page("/?meet=x&meet=%ff", **heads).partition("\r\n\r\n")
        assert " 200 " in heads and "text/html" in heads and page.startswith("<!DOCTYPE html>") and TOKEN not in page, heads
    rules = re.search("Content-Security-Policy: (.*)", heads)[1]
    for rule in ("default-src 'none'", "connect-src 'self'", "frame-ancestors 'none'", "base-uri 'none'", "form-action 'none'",
                 "script-src 'sha256-", "style-src 'sha256-"):
        assert rule in rules, rules
    assert "unsafe" not in rules and "Referrer-Policy: no-referrer" in heads and "nosniff" in heads, heads
    assert "innerHTML" not in page and not re.search(r"(src|href)=|https?://(?!meet)", page), "nothing from elsewhere"
    for heads in ({"Host": "evil.com"}, {"Origin": "https://evil.com"}, {"Sec_Fetch_Site": "cross-site"},
                  {"Sec_Fetch_Site": "cross-site", "Sec_Fetch_Mode": "navigate", "Sec_Fetch_Dest": "iframe"}):
        assert " 403 " in get_page(**heads), heads


def pair(code):
    return ask("POST", "/pair", {"code": code}, {"Authorization": None})


def test_pairing():
    pairing = server.Web.pairing
    assert pair("123456")[1]["error"]["code"] == "no_code"  # none is made unless a person can see it
    code = expect(200, "POST", "/pair/new")["code"]
    wrong = f"{(int(code) + 1) % 10**6:06}"
    assert re.fullmatch("[0-9]{6}", code)
    for bad in (wrong, "", code[:5], "\u0661" * 6):
        assert pair(bad)[0] in (400, 403)
    assert pair(code) == (200, {"token": TOKEN, "message": "This device is paired."})
    assert pair(code)[1]["error"]["code"] == "no_code", "it worked twice"
    code = expect(200, "POST", "/pair/new")["code"]
    wrong = f"{(int(code) + 1) % 10**6:06}"
    assert [pair(wrong)[1]["error"]["code"] for _ in range(6)] == ["wrong_code"] * 5 + ["no_code"]
    assert pair(code)[0] == 403, "guessing went on after five tries"
    old, new = (expect(200, "POST", "/pair/new")["code"] for _ in range(2))
    assert old == new or pair(old)[0] == 403 and pair(new)[0] == 200, "only the newest code counts"
    code = expect(200, "POST", "/pair/new")["code"]
    assert 590 < pairing.ends - time.time() <= 600
    pairing.ends = time.time() - 1
    assert pair(code)[1]["error"]["code"] == "no_code", "it worked after its time"
    assert " 401 " in raw(b"POST /pair/new HTTP/1.1\r\nHost: localhost\r\n\r\n")


def test_lines():
    expect(409, "POST", "/call/ask", {"text": "Why?"}, code="no_call")
    assert expect(200, "GET", "/call/lines")["lines"] == []
    expect(202, "POST", body={"meet": LINK, "repo": "one"})
    expect(409, "POST", "/call/ask", {"text": "Why?"}, code="no_call")  # only joining
    until("in_call")
    first = expect(200, "GET", "/call/lines")
    assert first["lines"] == [{"n": 1, "who": "heard", "text": "<i>Hello</i> from one"}] and first["last"] == 1, first
    for bad in ({}, {"text": " "}, {"text": "a" * 501}, {"text": "a\nb"}, {"text": 5}):
        expect(400, "POST", "/call/ask", bad, code="bad_request")
    expect(202, "POST", "/call/ask", {"text": "a" * 500})
    expect(202, "POST", "/call/ask", {"text": "stop"})
    time.sleep(0.1)
    reply = expect(200, "GET", "/call/lines?after=4")
    assert [(line["n"], line["text"]) for line in reply["lines"]] == [(5, "stop"), (6, "looked up search 'it'"), (7, "It does.")] and reply["last"] == 7, reply
    assert expect(200, "GET", "/call/lines?after=7")["lines"] == []
    for bad in "-1", "x", "1e3", "%D9%A1", "9" * 99:
        expect(400, "GET", f"/call/lines?after={bad}", code="bad_request")
    for _ in range(100):
        expect(202, "POST", "/call/ask", {"text": "More?"})
    time.sleep(1.5)  # the stand-in takes one every 0.01 s
    lines = expect(200, "GET", "/call/lines")["lines"]
    assert len(lines) == 200 and lines[-1]["n"] == 307, "only the last 200 are kept"
    ask("DELETE")
    expect(409, "POST", "/call/ask", {"text": "Why?"}, code="no_call")  # leaving
    until("ended")
    gone = expect(200, "GET", "/call/lines")
    assert gone["lines"] == [] and gone["last"] == 0 and gone["call"] is None, gone
    expect(202, "POST", body={"meet": LINK, "repo": "two"})
    until("in_call")
    second = expect(200, "GET", "/call/lines")
    assert second["last"] == 1 and "two" in second["lines"][0]["text"] and second["call"] != first["call"], second
    ask("DELETE")
    until("ended")
    kept = "".join(f.read_text(errors="replace") for f in DATA.rglob("*") if f.is_file())
    assert "Hello" not in kept and "More?" not in kept, "what was said is on disk"


def test_browser():
    """The page itself, from pairing to leaving."""
    repos.SAVED.write_text('{"one": "~/a", "two": "~/b"}')
    with sync_playwright() as p, p.chromium.launch(channel="chromium") as browser:
        page, wrong = browser.new_page(), []
        page.on("console", lambda m: m.type == "error" and wrong.append(m.text))
        page.on("pageerror", lambda e: wrong.append(str(e)))
        page.set_default_timeout(8000)
        page.goto(f"http://127.0.0.1:{PORT}/?meet={LINK}")
        page.fill("#code", expect(200, "POST", "/pair/new")["code"])
        page.click("#pair button")
        page.wait_for_selector("#send:visible")
        assert page.input_value("#meet") == LINK and page.url.endswith(f"{PORT}/")
        page.select_option("#project", label="one")
        page.click("#send button")
        page.wait_for_selector("#lines :text('<i>Hello</i> from one')")
        page.fill("#text", "Does it work?")
        page.press("#text", "Enter")
        page.wait_for_selector("#lines .subhi")
        assert "looked up search 'it'" in page.inner_text("#lines .looked")
        page.click("#other")
        page.select_option("#project", label="two")
        page.click("#switch button")
        page.wait_for_selector("#about:has-text('two, commit')")
        page.click("#leave")
        page.wait_for_selector("#send:visible")
        assert "Subhi was told to leave." in page.inner_text("#about") and not page.query_selector("#lines li")
        assert not wrong, wrong
        page.evaluate("localStorage.token = 'old'")
        page.reload()
        page.wait_for_selector("#pair:visible")
        assert page.evaluate("localStorage.token") is None
        # a code in the address pairs by itself, also when there is an old token, and is left alone if there is a good one
        address = f"http://127.0.0.1:{PORT}/"
        for token in "", "old":
            page.evaluate("token => localStorage.token = token", token)
            page.goto("about:blank")
            page.goto(f"{address}#code={expect(200, 'POST', '/pair/new')['code']}")
            page.wait_for_selector("#send:visible")
            assert page.url == address and page.evaluate("localStorage.token") == TOKEN
        code = expect(200, "POST", "/pair/new")["code"]
        page.goto(f"{address}#code={code}")
        page.wait_for_timeout(500)
        assert page.url == address and pair(code)[0] == 200
    repos.SAVED.unlink()


def test_requests():
    assert expect(200, "GET")["status"] == "idle"
    for path in ("/page.html", "/server.py", "/pair/", "/call/", "/call/lines/x", "/favicon.ico", "/%2e%2e/.env"):
        expect(404, "GET", path, code="not_found")
    expect(404, "GET", "/call/../.env", code="not_found")
    assert expect(200, "GET", "/call?x=/repos")["status"] == "idle"
    expect(405, "PUT", code="not_allowed")
    expect(405, "GET", "/pair", code="not_allowed")
    expect(405, "POST", "/", {}, code="not_allowed")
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
    before = ask("GET")[1]["budget"]
    assert before["limit"] == 1 and before["used"] == round(server.spent_this_month(), 4), before
    expect(202, "POST", body={"meet": LINK, "repo": "x"})
    assert round(until("in_call")["budget"]["used"] - before["used"], 4) == 0.01  # the call that is still going on
    ask("DELETE")
    assert round(until("ended")["budget"]["used"] - before["used"], 4) == 0.01  # and once only afterwards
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
        assert "pair" not in out and not re.search(r"(?<!\d)\d{6}(?!\d)", out), "a code was printed, and not to a terminal"


async def test_show():
    """What the command that opens the browser is given."""
    shown = []

    def show(address):
        shown.append((address, server.Web.pairing.code))
        os.kill(os.getpid(), signal.SIGTERM)

    with contextlib.redirect_stdout(io.StringIO()) as out:
        await server.serve(spare_port(), show)
    [(address, code)] = shown
    assert re.fullmatch(rf"http://127\.0\.0\.1:\d+/#code={code}", address) and code not in out.getvalue(), address


def test_terminal():
    """Started by a person, it shows them a code that works, and still not the token."""
    global PORT
    PORT = spare_port()
    ours, its = pty.openpty()
    p = subprocess.Popen([sys.executable, __file__, str(DATA), str(PORT)], stdout=its, stderr=its)
    os.close(its)
    try:
        out = ""
        while "10 minutes" not in out:
            out += os.read(ours, 9999).decode()
        assert f"http://127.0.0.1:{PORT}" in out and TOKEN not in out, out
        assert pair(re.search(r"(?<!\d)\d{6}(?!\d)", out)[0])[1]["token"] == TOKEN
    finally:
        p.terminate()
        p.wait(10)
        os.close(ours)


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
    for test in (test_token, test_web_pages, test_page, test_pairing, test_requests, test_links, test_one_call, test_races,
                 test_failures, test_repos, test_lines, test_browser, test_ten_calls, test_budget, test_settings, test_profile):
        began = time.monotonic()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            await asyncio.to_thread(test)
        print(f"ok  {test.__name__}  {time.monotonic() - began:.1f} s", flush=True)
    os.kill(os.getpid(), signal.SIGTERM)
    await service
    assert TOKEN not in out.getvalue(), "the token was printed"
    assert "Traceback" in out.getvalue(), "a crash should be explained in the terminal"
    assert "Hello" not in out.getvalue() and "More?" not in out.getvalue(), "what was said was printed"
    await test_show()
    print("ok  test_show")
    for test in test_stopping, test_terminal:
        await asyncio.to_thread(test)
        print(f"ok  {test.__name__}")


if len(sys.argv) == 3:  # test_stopping's own service, with the same stand-ins
    DATA = Path(sys.argv[1])
    server.ENV, server.LEDGER = DATA / ".env", DATA / "service.jsonl"
    asyncio.run(server.serve(int(sys.argv[2])))
else:
    atexit.register(shutil.rmtree, DATA, ignore_errors=True)
    asyncio.run(main())
    print("PASS")
