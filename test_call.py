"""One POST to the real service brings Jarvis into a fake two-way WebRTC call on localhost, where it is asked three things
aloud and one by typing, and then told to leave. Checks its answers are right and heard. Opens a browser window, takes under two minutes and costs
about $0.002.

  python test_call.py joining     instead: every way of joining and leaving, changing repo, and things breaking. Free, about four minutes"""
import asyncio, json, queue, re, shutil, socket, subprocess, sys, tempfile, threading, time, urllib.request
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import brain
import call as c
import repos, server, voice

PAGE = b"""<body><script>
// Like Meet in December 2026: takes the encoded audio off the connection, decodes it itself and plays it
// through its own AudioContext, so the connection's own audio track carries only silence.
function playLikeMeet(receiver) {
  const ctx = new AudioContext({sampleRate: 48000}), volume = ctx.createGain();
  volume.connect(ctx.destination);
  let at = 0;
  const decoder = new AudioDecoder({error: console.error, output(d) {
    const b = ctx.createBuffer(1, d.numberOfFrames, d.sampleRate);
    d.copyTo(b.getChannelData(0), {planeIndex: 0, format: 'f32-planar'}); d.close();
    const s = ctx.createBufferSource(); s.buffer = b; s.connect(volume);
    at = Math.max(at, ctx.currentTime + 0.05); s.start(at); at += b.duration;
  }});
  decoder.configure({codec: 'opus', sampleRate: 48000, numberOfChannels: 1});
  let n = 0;
  receiver.createEncodedStreams().readable.pipeTo(new WritableStream({write(f) {
    if (!f.data.byteLength) return; // the decoder closes for good on an empty frame
    decoder.decode(new EncodedAudioChunk({type: 'key', timestamp: 20000 * n++, data: f.data})); }}));
}
async function start() {
  const mic = await navigator.mediaDevices.getUserMedia({audio: true});
  const ac = new AudioContext(), far = ac.createMediaStreamDestination();
  const meet = new RTCPeerConnection({encodedInsertableStreams: true}), caller = new RTCPeerConnection({encodedInsertableStreams: true});
  const described = async (pc, sdp) => { // with every address in it, so none can arrive too early and be lost
    await pc.setLocalDescription(sdp);
    while (pc.iceGatheringState !== 'complete') await new Promise(r => setTimeout(r, 50));
    return pc.localDescription;
  };
  for (const pc of [meet, caller]) pc.addEventListener('track', e => playLikeMeet(e.receiver));
  const send = s => { const e = s.createEncodedStreams(); e.readable.pipeTo(e.writable); };
  mic.getTracks().forEach(t => send(meet.addTrack(t, mic)));
  far.stream.getTracks().forEach(t => send(caller.addTrack(t, far.stream)));
  await caller.setRemoteDescription(await described(meet, await meet.createOffer()));
  await meet.setRemoteDescription(await described(caller, await caller.createAnswer()));
  for (;;) { // the other person speaks when the test says so
    const src = ac.createBufferSource();
    src.buffer = await ac.decodeAudioData(await (await fetch('/next.wav', {cache: 'no-store'})).arrayBuffer());
    src.connect(far); src.start();
  }
}
// ---- the way in, as Meet shows it
const add = (tag, text, onclick) => document.body.appendChild(Object.assign(document.createElement(tag), {textContent: text, onclick}));
const enter = () => { const b = add('button', 'Leave call', () => { fetch('/left'); b.remove(); }); b.id = 'leave'; start(); };
const cover = (text, button) => { // a pop-up over the whole page
  const over = add('div', text);
  over.setAttribute('role', 'dialog');
  over.style = 'position: fixed; inset: 0; background: white';
  over.append(Object.assign(document.createElement('button'), {textContent: button, onclick: () => over.remove()}));
};
const out = (text, rejoin) => { // no longer in the call
  document.getElementById('leave').remove();
  const why = add('h1', text), b = rejoin && add('button', 'Rejoin', () => {
    fetch('/rejoin'); why.remove(); b.remove(); add('button', 'Join now', (e) => { e.target.remove(); enter(); }); });
};
({
  ask() { const b = add('button', 'Ask to join', () => { b.remove(); setTimeout(enter, 1500); }); },
  now() { const b = add('button', 'Join now', () => { b.remove(); enter(); }); },
  guest() { add('input').placeholder = 'Your name'; add('button', 'Ask to join').disabled = true; },
  denied() { const b = add('button', 'Ask to join', () => { b.remove(); add('h1', 'Someone in the call denied your request to join'); }); },
  cannot() { add('h1', "You can't join this video call"); add('button', 'Return to home screen'); },
  notice() { this.now(); cover('Your camera is off', 'Got it'); },
  terms() { this.now(); cover('New terms for someone@example.com', 'I agree'); },
  landing() { add('a', 'Sign in').href = '/elsewhere'; },
  nothing() {},
})[WAY]();
</script>"""


class Web(BaseHTTPRequestHandler):
    """Meet's page, and what the other person on the call says next."""
    way, clips, left, rejoined = "ask", queue.Queue(), [], []

    def do_GET(self):
        sound = self.path == "/next.wav"
        body = Web.clips.get() if sound else PAGE.replace(b"WAY", f"'{Web.way}'".encode())
        if self.path == "/left":
            Web.left.append(time.monotonic())
        if self.path == "/rejoin":
            Web.rejoined.append(time.monotonic())
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav" if sound else "text/html")
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass  # that call is over

    def log_message(self, *_): pass


def caller(text):
    """The other person on the call: the built-in Mac voice, so it cannot be mistaken for Jarvis's."""
    with tempfile.NamedTemporaryFile(suffix=".wav") as f:
        subprocess.run(["say", "-v", "Rishi", "-o", f.name, "--file-format=WAVE",
                        "--data-format=LEI16@22050", "--", text], check=True)
        return f.read()


def ask(method, path="/call", body=None):
    request = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", body and json.dumps(body).encode(),
                                     {"Authorization": f"Bearer {server.settings()['SUBHI_TOKEN']}"}, method=method)
    with urllib.request.urlopen(request, timeout=5) as r:
        return r.status, json.load(r)


async def until(check, seconds, what):
    end = time.monotonic() + seconds
    while not (got := check()):
        assert time.monotonic() < end, f"waited {seconds} s for {what}"
        await asyncio.sleep(0.05)
    return got


# ---------------------------------------------------------------- the whole way, for real

async def whole():
    global PORT
    said, got, seen, quiet_at = [], [], [], 0
    say, on_text = c.Call.say, brain.Jarvis.on_text

    async def listen_to_jarvis(self, text):
        nonlocal quiet_at
        left = await say(self, text)
        said.append(text)
        quiet_at = time.monotonic() + left
        return left

    async def listen_to_ears(self, text, named, typed=False):
        got.append("" if typed else text)
        await on_text(self, text, named, typed)

    async def watch():
        while True:
            now = (await asyncio.to_thread(ask, "GET"))[1]
            if not seen or seen[-1][1]["status"] != now["status"]:
                print(f"{time.monotonic() - t0:5.1f}s status: {now['status']}. {now['message']}", flush=True)
                seen.append((time.monotonic() - t0, now))
            seen[-1] = seen[-1][0], now
            await asyncio.sleep(0.2)

    async def spoken():
        """Jarvis has said something, and has finished."""
        await until(lambda: said and time.monotonic() > quiet_at + 1.5, 40, "Jarvis to finish speaking")

    c.Call.say, brain.Jarvis.on_text = listen_to_jarvis, listen_to_ears
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        PORT = s.getsockname()[1]
    server.ENV, server.LEDGER = DATA / ".env", DATA / "calls.jsonl"
    repos.SAVED, repos.LAST = DATA / "repos.json", DATA / "last_repo.json"
    repos.SAVED.write_text(json.dumps({"traceweave": {
        "path": "~/projects/traceweave-harness", "adapter": "traceweave", "name": "TraceWeave"}}))

    service = asyncio.create_task(server.serve(PORT))
    await until(lambda: server.Web.jarvis and server.Web.jarvis.ready or service.done(), 90, "the service to have its voice")
    assert not service.done(), service.result()
    c.SHOW_WORDS = True
    t0 = time.monotonic()
    code, reply = await asyncio.to_thread(ask, "POST", "/call", {"meet": "https://meet.google.com/abc-defg-hij", "repo": "traceweave"})
    assert code == 202 and time.monotonic() - t0 < 1, (code, reply)
    watching = asyncio.create_task(watch())
    await until(lambda: seen and seen[-1][1]["status"] == "in_call", 30, "Jarvis to be in the call")
    print(f"      from the request to being in the call: {seen[-1][0]:.1f} s", flush=True)
    await spoken()
    for clip in clips[:-1]:
        before = seen[-1][1]["questions"]
        Web.clips.put(clip)
        await until(lambda: seen[-1][1]["questions"] > before, 40, "an answer")
        await spoken()
    before = seen[-1][1]["questions"]
    await asyncio.to_thread(ask, "POST", "/call/ask", {"text": "which port does the demo page run on?"})
    await until(lambda: seen[-1][1]["questions"] > before, 40, "an answer to the typed question")
    await spoken()
    lines = (await asyncio.to_thread(ask, "GET", "/call/lines"))[1]["lines"]
    Web.clips.put(clips[-1])
    await until(lambda: seen[-1][1]["status"] == "ended", 25, "Jarvis to leave")
    watching.cancel()

    answers, end = " ".join(said), seen[-1][1]
    assert "every call" in answers, f"no answer to the first question: {answers!r}"
    assert re.search(r"78%|0\.78", answers), f"the wrong claim was not corrected: {answers!r}"
    assert "Let me check the code." in said, f"no Lookup for the third question: {answers!r}"
    assert "8765" in answers, f"the typed question was not answered: {answers!r}"
    assert {line["who"] for line in lines} == {"heard", "asked", "jarvis", "looked"}, lines
    assert not (await asyncio.to_thread(ask, "GET", "/call/lines"))[1]["lines"], "what was said outlived the call"
    assert re.search(r"600|10 minutes|ten minutes", answers), f"the Lookup did not give the time limit: {answers!r}"
    heard = " ".join(got).lower()
    assert "every call" in heard and re.search(r"78%|0\.78", heard) and "let me check" in heard, f"the caller did not hear Jarvis's answers: {heard!r}"
    assert [s["status"] for _, s in seen] == ["joining", "waiting_for_admission", "in_call", "ended"], seen
    assert "asked Jarvis to leave" in end["ended"] and end["questions"] >= 4 and end["cost"] > 0 and "error" not in end, end
    assert Web.left and not (c.PROFILE / "SingletonLock").is_symlink(), "it did not leave by the button, or left a browser open"
    service.cancel()
    await asyncio.wait([service])
    print(f"PASS: asked, answered and heard, three times, and once by typing, then left. {time.monotonic() - t0:.0f} s, ${end['cost']:.4f}")


# ---------------------------------------------------------------- joining and leaving, with stand-ins for voice and repos

async def joining():
    said, closed, seen, voiced, lines = [], [], [], [], []

    async def silence(text):
        if "unspeakable" in text:
            raise RuntimeError("no voice for that")
        voiced.append(text)
        return bytes(4800), 24000

    async def say(self, text):
        said.append(text)
        return await really_say(self, text)

    async def nothing(*_):
        pass

    def repo(name, wait=0.0, wrong=None):
        def open_repo():
            time.sleep(wait)
            if wrong:
                raise repos.RepoError(wrong)
            return SimpleNamespace(name=name, commit="abc", checking={}, brief=lambda: "", jargon=lambda most: [name])
        return open_repo

    def begin(way, open_repo, **more):
        Web.way, Web.clips = way, queue.Queue()  # the last call's page may still be waiting on the old one
        for old in said, closed, seen, voiced, lines, Web.left, Web.rejoined:
            old.clear()
        stop, changes = asyncio.Event(), asyncio.Queue()
        return stop, changes, asyncio.create_task(c.attend("https://meet.google.com/abc-defg-hij", open_repo, seen.append, stop, changes,
                                                           on_line=lambda who, text: lines.append((who, text)), **more))

    def statuses():
        return list(dict.fromkeys(s["status"] for s in seen))

    async def in_call(**more):
        """A new call that Jarvis has just been let into, and its page."""
        stop, _, task = begin("ask", repo("A"), **more)
        await until(lambda: any(s.startswith("Hi, I'm Jarvis") for s in said), 15, "the greeting")
        return stop, task, pages[-1]

    def heard():
        return " ".join(text for who, text in lines if who == "heard").lower()

    async def says(text, *expected):
        """The other person speaks, and it is heard."""
        Web.clips.put(caller(text))
        await until(lambda: all(word in heard() for word in expected), 15, f"{expected} to be heard, not {heard()!r}")

    async def refused(way, code, shown=""):
        task = begin(way, repo("A"))[2]
        try:
            raise AssertionError(await task)
        except c.CallError as e:
            assert e.code == code and shown in e.message and "@" not in e.message, (way, e.code, e.message)
        assert closed == ["A"] and statuses()[-1] == "ended", (closed, statuses())

    really_say, c.Call.say = c.Call.say, say
    voice.speech, brain.warm, c.JOIN_WAIT, c.BREATH = silence, nothing, 3, 1
    repos.close_repo = lambda r: closed.append(r.name)

    # let in while the repo is still being read; then another repo, one that fails, and out again
    stop, changes, task = begin("ask", repo("A", 9))
    await until(lambda: brain.greeting(None) in said, 15, "the greeting")
    await until(lambda: any("I've read A now" in s for s in said), 10, "news of the repo")
    changes.put_nowait(repo("B"))
    await until(lambda: any("switched to B" in s for s in said) and closed == ["A"], 5, "the change of repo")
    changes.put_nowait(repo("C", wrong="I couldn't open C."))
    await until(lambda: "I couldn't open C. I'll stay with B." in said, 5, "the failure to be said")
    assert seen[-1]["error"]["code"] == "repo_failed" and seen[-1]["repo"]["name"] == "B", seen[-1]
    changes.put_nowait(repo("D", 0.5))
    await asyncio.sleep(0.1)
    changes.put_nowait(repo("E"))  # asked for while D is being read: D is never used
    await until(lambda: closed == ["A", "D", "B"], 5, "D and B to be closed")
    assert "error" not in seen[-1] and not any("D" in s for s in said), said
    stop.set()
    done = await task
    assert set(done) == {"minutes", "questions", "cost", "ended"} and "told to leave" in done["ended"], done
    assert closed[-1] == "E" and Web.left and statuses() == ["joining", "waiting_for_admission", "in_call", "ended"], (closed, statuses())
    print("ok  asked in, repo changed, sent away", flush=True)

    # first in the room: silent until there is a sound; and the repo cannot be read. Then the browser is closed
    pages, enter = [], c.Call.__aenter__

    async def keep(self):
        pages.append(await enter(self))
        return self

    c.Call.__aenter__ = keep
    stop, changes, task = begin("now", repo("A", wrong="I couldn't open A."))
    await until(lambda: "in_call" in statuses(), 15, "the call")
    await asyncio.sleep(5)
    assert not said and seen[-1]["repo"]["status"] == "failed", said
    Web.clips.put(caller("Good morning"))
    await until(lambda: "Hi, I'm Jarvis. I couldn't open A." in said, 10, "a greeting after the first sound")
    await pages[-1].page.close()
    assert "browser was closed" in (await task)["ended"]
    print("ok  first in the room, no repo, browser closed", flush=True)

    # sent away before it was let in, with the repo still downloading: that must not be left behind
    c.ADMIT_WAIT = 60
    stop, changes, task = begin("denied", repo("A", 6))
    await until(lambda: "joining" in statuses(), 5, "the start")
    stop.set()
    assert "told to leave" in (await task)["ended"] and not closed
    await until(lambda: closed == ["A"], 10, "the download to be closed")
    print("ok  sent away early", flush=True)

    for way, code, shown in (
            ("denied", "not_admitted", "turned down. Meet showed: Someone in the call denied"), ("guest", "signed_out", ""),
            ("landing", "signed_out", ""), ("nothing", "no_join_button", "a way to join"),
            ("cannot", "not_admitted", "Meet showed: You can't join this video call / Return to home screen"),
            ("terms", "no_join_button", "I agree")):  # Jarvis agrees to nothing by itself
        await refused(way, code, shown)
        print(f"ok  {way}: {code}", flush=True)

    # a pop-up over the join button that only wants to be seen
    stop, _, task = begin("notice", repo("A"))
    await until(lambda: "in_call" in statuses(), 15, "the call")
    stop.set()
    await task
    print("ok  pop-up put away", flush=True)

    # one sentence that can't be voiced, a repo and a model that raise: each time the call goes on
    really_ask, asked = brain.ask, asyncio.Queue()

    async def model(http, messages, usage, tools):
        question = messages[1]["content"].rpartition("\n")[2]
        if "model" in question:
            raise ValueError("not what a model should send")
        yield {"content": "The first part is fine. The second is unspeakable. The third is fine again."}
        yield None

    def related(question, before):
        if "repo" in question:
            raise RuntimeError("a mistake in reading the repo")
        return ""

    brain.ask = model
    odd = SimpleNamespace(name="A", commit="abc", checking={}, brief=lambda: "", jargon=lambda most: [], tools=[], related=related)
    stop, _, task = begin("ask", lambda: odd, asked=asked)
    await until(lambda: any(s.startswith("Hi, I'm Jarvis") for s in said), 15, "the greeting")
    for n, wrong in enumerate(("what is in the repo?", "what does the model say?"), 1):
        asked.put_nowait(wrong)
        await until(lambda: voiced.count(brain.SORRY) > n, 10, f"an apology after {wrong!r}")  # once to have it ready
    asked.put_nowait("what is it?")
    await until(lambda: "The third is fine again." in voiced, 10, "the sentence after the one that failed")
    assert "The second is unspeakable." in said and "The second is unspeakable." not in voiced and not task.done(), (said, voiced)
    stop.set()
    assert (await task)["questions"] == 1
    brain.ask = really_ask
    print("ok  a sentence, the repo and the model fail: the call goes on", flush=True)

    # the transcriber is killed in the middle of a sentence; then again and again
    stop, task, call = await in_call()
    Web.clips.put(caller("Good morning everyone, today we will talk about the garden and then about the kitchen"))
    await asyncio.sleep(2.5)
    call.ears.kill()
    killed = time.monotonic()
    await until(lambda: "kitchen" in heard(), 15, f"the sentence, not {heard()!r}")
    assert "morning" in heard() and "garden" in heard(), heard()
    print(f"ok  transcriber killed: the whole sentence was heard {time.monotonic() - killed:.1f} s later", flush=True)
    for n in range(c.EARS - 1):
        old = call.ears
        old.kill()
        await until(lambda: call.ears is not old or call.reader.done(), 5, "the next transcriber")
    try:
        raise AssertionError(await task)
    except c.CallError as e:
        assert "stopped hearing" in e.message and "can't hear the call" in said[-1] and Web.left, (e.message, said)
    print("ok  transcriber killed too often: says so, and leaves by the button", flush=True)

    # the page crashes: back into the same call, and hearing it. The third time is too much
    stop, task, call = await in_call()
    for n in range(c.BACK + 1):
        Web.clips = queue.Queue()  # the crashed page may still be waiting on the old one
        crashed = time.monotonic()
        with suppress(c.Error):
            await call.page.goto("chrome://crash")
        if n < c.BACK:
            await until(lambda: sum("dropped out" in s for s in said) > n, 20, "Jarvis to be back")
            print(f"    back in {time.monotonic() - crashed:.1f} s", flush=True)
            await says(("Good morning", "Nice garden")[n], ("morning", "garden")[n])
    end = (await task)["ended"]
    assert "lost its connection" in end and "gone back in 2 times" in end, end
    print(f"ok  page crashed: back twice, then {end!r}", flush=True)

    # Meet loses the connection and offers a way back
    stop, task, call = await in_call()
    Web.clips = queue.Queue()
    await call.page.evaluate("out('You lost your network connection', true)")
    await until(lambda: any("dropped out" in s for s in said), 25, "Jarvis to be back")
    await says("Good morning", "morning")
    assert len(Web.rejoined) == 1 and seen[-1]["status"] == "in_call", (Web.rejoined, seen[-1])
    stop.set()
    assert "told to leave" in (await task)["ended"]
    print("ok  connection lost: back by the Rejoin button, and hearing", flush=True)

    # turned down on the way back: it doesn't ask again. No internet: it tries twice
    for way, offline, tries, why in ("denied", False, 1, "turned down"), ("now", True, c.BACK, "Check the Mac's internet connection."):
        _, task, call = await in_call()
        Web.way, silent = way, len(said)
        await call.ctx.set_offline(offline)
        really_join, joins = c.join, []

        async def count(*a):
            joins.append(a)
            return await really_join(*a)

        c.join = count
        with suppress(c.Error):
            await call.page.goto("chrome://crash")
        end = (await asyncio.wait_for(task, 40))["ended"]
        c.join = really_join
        assert end.startswith("Jarvis lost its connection") and why in end and len(joins) == tries and len(said) == silent, (end, len(joins), said)
        print(f"ok  page crashed, then {way}{', offline' * offline}: {end}", flush=True)

    # and the times when Jarvis must not go back, whatever is offered
    for text, rejoin, why in (("You lost your network connection", False, "offered no way back"),
                              ("You've been removed from the meeting", True, "removed from the call"),
                              ("The meeting has ended", True, "The call ended"), ("You left the meeting", True, "The call ended")):
        _, task, call = await in_call()
        await call.page.evaluate("([text, rejoin]) => out(text, rejoin)", [text, rejoin])
        end = (await asyncio.wait_for(task, 30))["ended"]
        assert why in end and not Web.rejoined and not any("dropped out" in s for s in said), (text, end)
        print(f"ok  {text!r}: {end}", flush=True)

    stop, changes, task = begin("ask", repo("A"), budget=0)
    assert "budget" in (await task)["ended"] and seen[-1]["error"]["code"] == "budget_reached" and "budget" in said[-1], said
    print("ok  budget used up", flush=True)
    assert not (c.PROFILE / "SingletonLock").is_symlink()
    print("PASS")


for t, want in {"Jarvis, hello": 1, "I think Jervis is right": 1, "JARVIS": 1, "the service": 0, "Travis CI": 0, "JavaScript": 0, "a jar": 0}.items():
    assert bool(brain.NAME.search(t)) == bool(want), t
DATA = Path(tempfile.mkdtemp())
# Both ends are on this Mac, and some networks do not let it reach its own address.
c.Call.ARGS = c.Call.ARGS + ["--allow-loopback-in-peer-connection"]
srv = ThreadingHTTPServer(("localhost", 0), Web)
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()
c.PROFILE, c.MEET = DATA / "profile", f"http://localhost:{srv.server_port}"  # never the real profile, nor the real Meet
try:
    if sys.argv[1:] == ["joining"]:
        asyncio.run(joining())
    else:
        clips = [caller(text) for text in (
            "Jarvis. [[slnc 1000]] How does the tracer record the ground truth?",
            "Jarvis, confirm that static analysis [[slnc 600]] got ninety percent recall.",
            "Jarvis, check the code and tell me how long a test run can take before it is cut off.",
            "Jarvis, leave.")]
        asyncio.run(whole())
finally:
    shutil.rmtree(DATA, ignore_errors=True)
