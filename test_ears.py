"""How well does ears.swift hear? Synthetic voices at call quality, with and without the words to expect. Free, offline,
about two minutes. Fails if the name is caught less, or heard where it wasn't said, or if hints stop helping.
python test_ears.py        -v prints every line it heard, not only the wrong ones"""
import json, re, statistics, subprocess, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import brain

VOICES = ["Rishi", "Tara", "Aman", "Samantha", "Daniel"]
HINTS = ["PyCG", "TraceWeave", "Kokoro", "toolz", "Playwright", "Pyright", "Switchboard", "MiniLM", "open_repo", "build_ears",
         "httpx", "Jedi", "combiner", "spent_this_month", "call", "run", "answer", "start"]
SAID = [  # (what is said, the project words in it)
    ("Jarvis, what does Pie C G do?", ["PyCG"]),
    ("Jarvis, how does TraceWeave use click and toolz?", ["TraceWeave", "toolz"]),
    ("Jarvis, what does the function open repo do?", ["open repo"]),
    ("Jarvis, which model does Switchboard use for embeddings, is it Mini L M?", ["Switchboard", "MiniLM"]),
    ("Jarvis, does the test use Playwright or Pyright?", ["Playwright", "Pyright"]),
    ("We could swap Kokoro for another voice.", ["Kokoro"]),
    ("Does build ears use httpx?", ["build ears", "httpx"]),
    ("Jarvis", []), ("Hey Jarvis", []), ("Jarvis, stop.", []),
    ("JavaScript is fine for this.", []), ("The service is down again.", []), ("Travis runs the tests.", []),
    ("The tools we bought last year are in the garage.", []),
    ("Could you play the right side of the video again?", []),
    ("We have to trace what we've spent this month.", []),
    ("A pirate found the coconut.", []),
]
RATE, STEP = 16000, 800  # 50 ms, as in ears.swift

def clip(folder, voice, text):
    """Speech squeezed to 16 kbit/s and back, at an ordinary loudness, with some noise, ending where the speech does."""
    f = folder / f"{voice}{abs(hash(text))}"
    for command in (["say", "-v", voice, "-o", f"{f}.aiff", text],
                    ["afconvert", "-f", "m4af", "-d", f"aac@{RATE}", "-c", "1", "-b", "16000", f"{f}.aiff", f"{f}.m4a"],
                    ["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", f"{f}.m4a", f"{f}.wav"]):
        subprocess.run(command, check=True, capture_output=True)
    x = np.frombuffer(Path(f"{f}.wav").read_bytes().split(b"data", 1)[1][4:], "<i2").astype(float)
    x *= 3000 / np.sqrt((x[abs(x) > 300] ** 2).mean())
    x = x[:len(x) // STEP * STEP]
    loud = np.sqrt((x.reshape(-1, STEP) ** 2).mean(1)) > 0.005 * 32768
    return hiss(x[:(np.flatnonzero(loud)[-1] + 1) * STEP])


def hiss(x):
    return np.clip(x + np.random.default_rng(1).normal(0, 40, len(x)), -32768, 32767).astype("<i2")


class Ears:
    def __init__(self, exe, hints):
        self.p = subprocess.Popen([exe, "Jarvis", hints], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.lines = []
        self.reader = threading.Thread(target=self.read)
        self.reader.start()

    def read(self):
        for line in self.p.stdout:
            self.lines.append((time.monotonic(), json.loads(line)))

    def feed(self, x, speed):
        at = time.monotonic()
        for i in range(0, len(x), STEP):
            at += STEP / RATE / speed
            time.sleep(max(at - time.monotonic(), 0))  # a sound is there only once it has been made
            self.p.stdin.write(x[i:i + STEP].tobytes())
            self.p.stdin.flush()

    def hear(self, x, speed=20):
        """-> what was heard, whether the name was, and ms from the end of the speech to the last line."""
        n = len(self.lines)
        self.feed(np.concatenate([hiss(np.zeros(RATE // 5)), x]), speed)
        end = time.monotonic()
        self.feed(hiss(np.zeros(RATE)), speed)
        # Until a line comes after the end: "Jarvis," often gets one of its own before that. A busy Mac can be slow
        while not (self.lines[n:] and self.lines[-1][0] > end) and time.monotonic() < end + 6:
            time.sleep(0.02)
        time.sleep(0.35)  # there may be a second line
        got = self.lines[n:]
        name = any(brain.named(r["text"], r["guesses"]) for _, r in got)
        return " ".join(r["text"] for _, r in got), name, (got[-1][0] - end) * 1000 if got else None

    def close(self):
        self.p.stdin.close()
        self.reader.join(10)
        return self.p.wait(10)


def has(word, text):
    """In the project's own spelling: "trace weave" doesn't count."""
    return re.search(rf"\b{re.escape(word)}\b", text, re.I) is not None


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        exe, hints, none = tmp / "ears", tmp / "hints", tmp / "missing"
        subprocess.run(["swiftc", "-parse-as-library", "-O", Path(__file__).with_name("ears.swift"), "-o", exe], check=True)
        hints.write_text("\n".join(HINTS))
        cases = [(v, *s) for v in VOICES for s in SAID]
        with ThreadPoolExecutor(6) as pool:
            clips = list(pool.map(lambda c: clip(tmp, c[0], c[1]), cases))

        def run(file, clips):
            ears = Ears(exe, file)
            return [ears.hear(x) for x in clips], ears.close()

        half = len(clips) // 2
        with ThreadPoolExecutor(4) as pool:
            parts = list(pool.map(run, [none, none, hints, hints], [clips[:half], clips[half:]] * 2))
        results = [(a[0] + b[0], a[1] or b[1]) for a, b in (parts[:2], parts[2:])]

        # In real time, and with the hints file appearing, then emptied, while ears runs.
        file = tmp / "later"
        ears = Ears(exe, file)
        ears.feed(hiss(np.zeros(3 * RATE)), 1)
        weave = clips[VOICES.index("Samantha") * len(SAID) + 1]  # her TraceWeave
        texts = []
        for content in (None, "TraceWeave\n", ""):
            if content is not None:
                file.write_text(content)
            texts.append(ears.hear(weave, 1)[0])
        file.write_text("\n".join(HINTS))
        waits = [ms for x in clips[::17] if (ms := ears.hear(x, 1)[2])]
        ended = ears.close()

    print(f"{'':16}{'words caught':>14}{'put in wrongly':>16}{'name caught':>13}{'false alarms':>14}")
    score = {}
    for label, (heard, code) in zip(("without hints", "with hints"), results):
        words = wrong = name = alarms = 0
        for (voice, said, want), (text, named, _) in zip(cases, heard):
            words += sum(has(w, text) for w in want)
            extra = [h for h in HINTS[:13] if has(h.replace("_", " "), text) and h.replace("_", " ") not in want]
            wrong += len(extra)
            name += named and "Jarvis" in said
            alarms += named and "Jarvis" not in said
            if "-v" in sys.argv or extra or named != ("Jarvis" in said):
                print(f"  {voice}: {said!r} -> {text!r}")
        score[label] = words, wrong, name, alarms
        total = sum(len(c[2]) for c in cases), sum("Jarvis" in c[1] for c in cases)
        print(f"{label:16}{f'{words}/{total[0]}':>14}{wrong:>16}{f'{name}/{total[1]}':>13}{alarms:>14}")
        assert code == 0, "ears failed"
    print(f"median {statistics.median(waits):.0f} ms from the end of the speech to the line, 300 of it the pause")
    print("hints file missing, there, emptied:", texts)

    # The transcribers vary a little from run to run. On these clips the name was caught 40 times of 40, with no false alarm.
    bad = [f"{label}: the name was caught {name} times, {alarms} false alarms"
           for label, (_, _, name, alarms) in score.items() if name < 37 or alarms > 1]
    before, after = score["without hints"], score["with hints"]
    if after[0] < 40 or after[0] < before[0] + 20 or after[1] > 2:
        bad.append("hints don't help enough, or put in words that weren't said")
    if ["TraceWeave" in t for t in texts] != [False, True, False]:
        bad.append("ears doesn't follow the hints file")
    if ended != 0:
        bad.append(f"ears ended with {ended}")
    sys.exit("FAILED: " + "; ".join(bad) if bad else 0)


if __name__ == "__main__":
    main()
