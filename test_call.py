"""Fake two-way WebRTC call on localhost: ask Subhi three things, the last needing a Lookup,
and check its answers are right and heard."""
import asyncio, re, subprocess, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

import brain
import call as c

PAGE = b"""<script>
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
  const ac = new AudioContext(), far = ac.createMediaStreamDestination(), src = ac.createBufferSource();
  src.buffer = await ac.decodeAudioData(await (await fetch('/clip.wav')).arrayBuffer());
  src.connect(far);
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
  await new Promise(r => setTimeout(r, 1000));
  src.start();
}
</script>"""


class Web(BaseHTTPRequestHandler):
    def do_GET(self):
        body = CLIP if self.path == "/clip.wav" else PAGE
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav" if body is CLIP else "text/html")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_): pass


def caller(text):
    """The other person on the call: the built-in Mac voice, so it cannot be mistaken for Subhi's."""
    with tempfile.NamedTemporaryFile(suffix=".wav") as f:
        subprocess.run(["say", "-v", "Rishi", "-o", f.name, "--file-format=WAVE",
                        "--data-format=LEI16@22050", "--", text], check=True)
        return f.read()


async def main():
    got, t0 = [], time.time()
    log = lambda *a: print(f"{time.time() - t0:5.1f}s", *a, flush=True)

    async def on_text(text, named):
        log("heard:", text, "(name)" if named else "")
        got.append(text)
        await subhi.on_text(text, named)

    async with brain.client() as http, c.Call(on_text, profile=tempfile.mkdtemp()) as call:
        said = []

        async def say(text):
            said.append(text)
            return await call.say(text)

        subhi = brain.Subhi(http, say, call.hush, call.quiet_for, log)
        await brain.warm(http)
        await call.ctx.grant_permissions(["microphone"])  # as in a real call
        await call.page.goto(f"http://localhost:{srv.server_port}/")
        await call.page.evaluate("start()")
        await asyncio.sleep(8)
        report = await call.page.evaluate("window.__subhi.report()")
        assert '"connected","connected"' in report, f"the fake call itself did not connect: {report}"
        await asyncio.sleep(68)
    answers = " ".join(said)
    assert "every call" in answers, f"no answer to the first question: {answers!r}"
    assert "78%" in answers, f"the wrong claim was not corrected: {answers!r}"
    assert "Let me check the code." in said, f"no Lookup for the third question: {answers!r}"
    assert re.search(r"600|10 minutes|ten minutes", answers), f"the Lookup did not give the time limit: {answers!r}"
    heard = " ".join(got).lower()
    assert "every call" in heard and "78%" in heard and "let me check" in heard, f"the caller did not hear Subhi's answers: {heard!r}"
    print("PASS: asked, answered and heard, three times")


for t, want in {"Subhi, hello": 1, "I think Subi is right": 1, "So B, how": 1, "so be it": 0, "So be it": 0, "sub header": 0}.items():
    assert bool(brain.NAME.search(t)) == bool(want), t
CLIP = caller("Subhi. [[slnc 1000]] How does the tracer record the ground truth? [[slnc 20000]] "
              "Subhi, confirm that static analysis [[slnc 600]] got ninety percent recall. [[slnc 20000]] "
              "Subhi, check the code and tell me how long a test run can take before it is cut off.")
# Both ends are on this Mac, and some networks do not let it reach its own address.
c.Call.ARGS = c.Call.ARGS + ["--allow-loopback-in-peer-connection"]
srv = HTTPServer(("localhost", 0), Web)
threading.Thread(target=srv.serve_forever, daemon=True).start()
asyncio.run(main())
