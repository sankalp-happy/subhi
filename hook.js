// Runs in the page before Meet does. Gives Meet Jarvis's voice as the microphone and copies out the sound
// of the call instead of playing it. The Mac's real microphone is never opened.
(() => {
  if (!navigator.mediaDevices || window.__jarvis) return;
  const PC = window.RTCPeerConnection, { connect, disconnect } = AudioNode.prototype;
  const srcObject = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "srcObject");
  let out, mouth, ear, mix, next = 0;
  const playing = new Set(), calls = [], sources = new Map(), mine = new Set(), speakers = new WeakMap();

  // ---- Jarvis's voice, as Meet's microphone
  const voice = () => {
    if (!mouth) { out = new AudioContext({ sampleRate: 48000 }); mouth = out.createMediaStreamDestination(); }
    const track = mouth.stream.getAudioTracks()[0].clone(); // Meet stops tracks it is done with
    mine.add(track.id);
    return track;
  };
  MediaDevices.prototype.getUserMedia = async (c = {}) => {
    if (!c.audio) throw new DOMException("Jarvis has no camera", "NotFoundError");
    return new MediaStream([voice()]);
  };

  // ---- the call's sound, to Jarvis
  const hear = (track, from) => {
    if (sources.has(track.id) || mine.has(track.id)) return;
    if (!ear) {
      ear = new AudioContext({ sampleRate: 16000 });
      mix = ear.createGain();
      // ponytail: ScriptProcessor is deprecated, but a worklet module can be blocked by the page's CSP
      const tap = ear.createScriptProcessor(1024, 1, 1);
      tap.onaudioprocess = (e) => {
        const f = e.inputBuffer.getChannelData(0), b = new Uint8Array(f.length * 2), v = new DataView(b.buffer);
        for (let i = 0; i < f.length; i++) v.setInt16(i * 2, Math.max(-1, Math.min(1, f[i])) * 32767, true);
        for (const s of sources.values()) {
          s.meter.getFloatTimeDomainData(s.wave);
          s.peak = s.wave.reduce((m, x) => Math.max(m, Math.abs(x)), s.peak);
        }
        window.__jarvisHear(btoa(String.fromCharCode(...b)));
      };
      connect.call(mix, tap);
      connect.call(tap, ear.destination);
    }
    const stream = new MediaStream([track]), node = ear.createMediaStreamSource(stream), meter = ear.createAnalyser();
    connect.call(node, meter);
    connect.call(meter, mix);
    const source = { from, meter, wave: new Float32Array(meter.fftSize), peak: 0 };
    sources.set(track.id, source);
    if (from === "connection") {
      // Chrome hands WebAudio only silence for a remote track unless an element is playing it too
      source.player = new Audio();
      source.player.muted = true;
      srcObject.set.call(source.player, stream);
      source.player.play();
    }
  };

  // Meet decodes the call itself and plays it from its own AudioContexts (December 2026), which leaves the
  // connection's tracks silent. So stand in for the speakers: whatever is sent there comes to us instead.
  const speakerFor = (dest) => {
    if (!speakers.has(dest)) {
      const stand = dest.context.createGain(), copy = dest.context.createMediaStreamDestination();
      const hush = dest.context.createGain();
      hush.gain.value = 0; // still connected, so the page's audio keeps running
      connect.call(stand, copy);
      connect.call(connect.call(stand, hush), dest);
      speakers.set(dest, stand);
      hear(copy.stream.getAudioTracks()[0], "speakers");
    }
    return speakers.get(dest);
  };
  const toSpeakers = (d) => d instanceof AudioDestinationNode && d.context instanceof AudioContext && d.context !== ear;
  AudioNode.prototype.connect = function (d, ...a) {
    if (!toSpeakers(d)) return connect.call(this, d, ...a);
    connect.call(this, speakerFor(d), ...a);
    return d;
  };
  AudioNode.prototype.disconnect = function (d, ...a) {
    return arguments.length ? disconnect.call(this, toSpeakers(d) ? speakerFor(d) : d, ...a) : disconnect.call(this);
  };

  // Two other ways a page can play a call: the connection's own tracks, and a stream on an element.
  window.RTCPeerConnection = class extends PC {
    constructor(...a) {
      super(...a);
      calls.push(this);
      this.addEventListener("track", (e) => e.track.kind === "audio" && hear(e.track, "connection"));
    }
  };
  Object.defineProperty(HTMLMediaElement.prototype, "srcObject", {
    ...srcObject,
    set(s) {
      srcObject.set.call(this, s);
      if (s instanceof MediaStream && s.getAudioTracks().length) {
        this.muted = true;
        s.getAudioTracks().forEach((t) => hear(t, "element"));
      }
    },
  });

  window.__jarvis = {
    async report() { // where the sound stops, for when Jarvis hears nothing
      const received = [];
      for (const pc of calls) (await pc.getStats()).forEach((s) => s.type === "inbound-rtp" && s.kind === "audio" &&
        received.push(s.bytesReceived));
      return JSON.stringify({ connections: calls.map((pc) => pc.connectionState), received, listener: ear?.state,
        loudest: [...sources.values()].map((s) => `${s.from} ${s.peak.toFixed(3)}`) });
    },
    play(b64, rate) { // Int16 mono PCM, queued after whatever is already playing
      voice().stop();
      const s = atob(b64), n = s.length >> 1, buf = out.createBuffer(1, n, rate), f = buf.getChannelData(0);
      for (let i = 0; i < n; i++) f[i] = (((s.charCodeAt(2 * i) | (s.charCodeAt(2 * i + 1) << 8)) << 16) >> 16) / 32768;
      const src = out.createBufferSource();
      src.buffer = buf; src.connect(mouth);
      next = Math.max(next, out.currentTime); src.start(next); next += buf.duration;
      playing.add(src); src.onended = () => playing.delete(src);
      return next - out.currentTime;
    },
    stop() { playing.forEach((s) => s.stop()); playing.clear(); next = 0; },
  };
})();
