"""One POST to the real service brings Subhi into a fake two-way WebRTC call on localhost, where it is asked three things
aloud and one by typing, and then told to leave. Checks its answers are right and heard. Opens a browser window, takes under two minutes and costs
about $0.002.

  python test_call.py joining     instead: every way of joining and leaving, and changing repo. Free, about a minute"""
import asyncio, json, queue, re, shutil, socket, subprocess, sys, tempfile, threading, time, urllib.request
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
    src.buffer = await ac.decodeAudioData(await (await fetch('/next.wav')).arrayBuffer());
    src.connect(far); src.start();
  }
}
// ---- the way in, as Meet shows it
const add = (tag, text, onclick) => document.body.appendChild(Object.assign(document.createElement(tag), {textContent: text, onclick}));
const enter = () => { const b = add('button', 'Leave call', () => { fetch('/left'); b.remove(); }); start(); };
({
  ask() { const b = add('button', 'Ask to join', () => { b.remove(); setTimeout(enter, 1500); }); },
  now() { const b = add('button', 'Join now', () => { b.remove(); enter(); }); },
  guest() { add('input').placeholder = 'Your name'; add('button', 'Ask to join').disabled = true; },
  denied() { const b = add('button', 'Ask to join', () => { b.remove(); add('div', 'Someone in the call denied your request to join'); }); },
  landing() { add('a', 'Sign in').href = '/elsewhere'; },
  nothing() {},
})[WAY]();
</script>"""


class Web(BaseHTTPRequestHandler):
    """Meet's page, and what the other person on the call says next."""
    way, clips, left = "ask", queue.Queue(), []

    def do_GET(self):
        sound = self.path == "/next.wav"
        body = Web.clips.get() if sound else PAGE.replace(b"WAY", f"'{Web.way}'".encode())
        if self.path == "/left":
            Web.left.append(time.monotonic())
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav" if sound else "text/html")
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass  # that call is over

    def log_message(self, *_): pass


def caller(text):
    """The other person on the call: the built-in Mac voice, so it cannot be mistaken for Subhi's."""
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
    say, on_text = c.Call.say, brain.Subhi.on_text

    async def listen_to_subhi(self, text):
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
        """Subhi has said something, and has finished."""
        await until(lambda: said and time.monotonic() > quiet_at + 1.5, 40, "Subhi to finish speaking")

    c.Call.say, brain.Subhi.on_text = listen_to_subhi, listen_to_ears
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        PORT = s.getsockname()[1]
    server.ENV, server.LEDGER = DATA / ".env", DATA / "calls.jsonl"
    repos.SAVED, repos.LAST = DATA / "repos.json", DATA / "last_repo.json"
    repos.SAVED.write_text(json.dumps({"traceweave": {
        "path": "~/projects/traceweave-harness", "adapter": "traceweave", "name": "TraceWeave"}}))

    service = asyncio.create_task(server.serve(PORT))
    await until(lambda: server.Web.loop or service.done(), 90, "the service")
    assert not service.done(), service.result()
    c.SHOW_WORDS = True
    t0 = time.monotonic()
    code, reply = await asyncio.to_thread(ask, "POST", "/call", {"meet": "https://meet.google.com/abc-defg-hij", "repo": "traceweave"})
    assert code == 202 and time.monotonic() - t0 < 1, (code, reply)
    watching = asyncio.create_task(watch())
    await until(lambda: seen and seen[-1][1]["status"] == "in_call", 30, "Subhi to be in the call")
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
    await until(lambda: seen[-1][1]["status"] == "ended", 25, "Subhi to leave")
    watching.cancel()

    answers, end = " ".join(said), seen[-1][1]
    assert "every call" in answers, f"no answer to the first question: {answers!r}"
    assert "78%" in answers, f"the wrong claim was not corrected: {answers!r}"
    assert "Let me check the code." in said, f"no Lookup for the third question: {answers!r}"
    assert "8765" in answers, f"the typed question was not answered: {answers!r}"
    assert {line["who"] for line in lines} == {"heard", "asked", "subhi", "looked"}, lines
    assert not (await asyncio.to_thread(ask, "GET", "/call/lines"))[1]["lines"], "what was said outlived the call"
    assert re.search(r"600|10 minutes|ten minutes", answers), f"the Lookup did not give the time limit: {answers!r}"
    heard = " ".join(got).lower()
    assert "every call" in heard and "78%" in heard and "let me check" in heard, f"the caller did not hear Subhi's answers: {heard!r}"
    assert [s["status"] for _, s in seen] == ["joining", "waiting_for_admission", "in_call", "ended"], seen
    assert "asked Subhi to leave" in end["ended"] and end["questions"] >= 4 and end["cost"] > 0 and "error" not in end, end
    assert Web.left and not (c.PROFILE / "SingletonLock").is_symlink(), "it did not leave by the button, or left a browser open"
    service.cancel()
    await asyncio.wait([service])
    print(f"PASS: asked, answered and heard, three times, and once by typing, then left. {time.monotonic() - t0:.0f} s, ${end['cost']:.4f}")


# ---------------------------------------------------------------- joining and leaving, with stand-ins for voice and repos

async def joining():
    said, closed, seen = [], [], []

    async def silence(text):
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
            return SimpleNamespace(name=name, commit="abc", checking={}, brief=lambda: "")
        return open_repo

    def begin(way, open_repo, **more):
        Web.way, Web.clips = way, queue.Queue()  # the last call's page may still be waiting on the old one
        for old in said, closed, seen, Web.left:
            old.clear()
        stop, changes = asyncio.Event(), asyncio.Queue()
        return stop, changes, asyncio.create_task(c.attend("https://meet.google.com/abc-defg-hij", open_repo, seen.append, stop, changes, **more))

    def statuses():
        return list(dict.fromkeys(s["status"] for s in seen))

    async def refused(way, code):
        task = begin(way, repo("A"))[2]
        try:
            raise AssertionError(await task)
        except c.CallError as e:
            assert e.code == code, (way, e.code, e.message)
        assert closed == ["A"] and statuses()[-1] == "ended", (closed, statuses())

    really_say, c.Call.say = c.Call.say, say
    voice.speech, brain.warm, c.JOIN_WAIT = silence, nothing, 3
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
    await until(lambda: "Hi, I'm Subhi. I couldn't open A." in said, 10, "a greeting after the first sound")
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

    for way, code in (("denied", "not_admitted"), ("guest", "signed_out"), ("landing", "signed_out"), ("nothing", "no_join_button")):
        await refused(way, code)
        print(f"ok  {way}: {code}", flush=True)

    stop, changes, task = begin("ask", repo("A"), budget=0)
    assert "budget" in (await task)["ended"] and seen[-1]["error"]["code"] == "budget_reached" and "budget" in said[-1], said
    print("ok  budget used up", flush=True)
    assert not (c.PROFILE / "SingletonLock").is_symlink()
    print("PASS")


for t, want in {"Subhi, hello": 1, "I think Subi is right": 1, "So B, how": 1, "so be it": 0, "So be it": 0, "sub header": 0}.items():
    assert bool(brain.NAME.search(t)) == bool(want), t
DATA = Path(tempfile.mkdtemp())
# Both ends are on this Mac, and some networks do not let it reach its own address.
c.Call.ARGS = c.Call.ARGS + ["--allow-loopback-in-peer-connection"]
srv = ThreadingHTTPServer(("localhost", 0), Web)
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()
c.PROFILE, c.SHOT, c.MEET = DATA / "profile", DATA / "shot.png", f"http://localhost:{srv.server_port}"  # never the real profile, nor the real Meet
try:
    if sys.argv[1:] == ["joining"]:
        asyncio.run(joining())
    else:
        clips = [caller(text) for text in (
            "Subhi. [[slnc 1000]] How does the tracer record the ground truth?",
            "Subhi, confirm that static analysis [[slnc 600]] got ninety percent recall.",
            "Subhi, check the code and tell me how long a test run can take before it is cut off.",
            "Subhi, leave.")]
        asyncio.run(whole())
finally:
    shutil.rmtree(DATA, ignore_errors=True)
