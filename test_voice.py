"""Does code sound right when Jarvis reads it aloud?
python test_voice.py          checks the words only: instant, nothing to install but numpy and httpx
python test_voice.py voice    also speaks each line and has the Mac write down what it heard, about a minute.
                              Nothing is played. Needs the voice, macOS 26 and swiftc"""
import json, re, statistics, subprocess, sys, tempfile, time
from pathlib import Path

import numpy as np

import voice

CASES = [  # what the model wrote, what the voice is given, and what the transcriber may make of it ("Jason" is fine)
    ("The limit is TW_TIMEOUT, or 60 seconds.", "The limit is TW timeout, or 60 seconds.", r"t ?w time ?out"),
    ("It uses sys.monitoring to watch calls.", "It uses siss dot monitoring to watch calls.", r"[sc][iy]ss? (dot )?monitoring"),
    ("That happens in import_files, near the top.", "That happens in import files, near the top.", "import files"),
    ("The function openConnection retries.", "The function open connection retries.", "open connection retries"),
    ("The limit is set in sandbox.py, not here.", "The limit is set in sandbox dot pie, not here.", r"sand ?box (dot )?(pi|py|pie)\b"),
    ("It listens on 127.0.0.1 only.", "It listens on 127 dot 0 dot 0 dot 1 only.", r"127\b.*\b(1|one) only"),
    ("This was fixed in v1.2.3 last week.", "This was fixed in version 1 dot 2 dot 3 last week.", "version 1 (dot )?2 (dot )?3"),
    ("Turn it off with --no-shell when you start.", "Turn it off with dash dash no-shell when you start.",
     "dash dash no shell"),
    ("Sorting takes O(n log n) time.", "Sorting takes O of n log n time.", r"\bo of (n|en|end) log (n|en|end)\b"),
    ("It looks in ~/projects first.", "It looks in home slash projects first.", "home slash projects"),
    ("The model behind it is gpt-oss-120b.", "The model behind it is G P T, O S S, 120 B.", "gpt oss 120 ?b"),
    ("The code is at https://github.com/pallets/click for all.", "The code is at github dot com slash pallets slash click for all.",
     r"git ?hub (dot )?com slash pal\w+ slash click"),
    ("Run `pytest` before you **push** it.", "Run pie test before you push it.", "(pi|py|pie) ?test before you push it"),
    ("It calls `get_user_by_id()` once.", "It calls get user by ID once.", "get user by i ?d once"),
    ("Results go to build/calls.jsonl after that.", "Results go to build slash calls dot jason L after that.",
     r"build ?slash ?calls (dot )?(jason|json) ?l"),
    ("Its settings are in config.yaml.", "Its settings are in config dot yammel.", r"config (dot )?(yammel|yamel|yaml)"),
    ("The parser returns None if x == 0.", "The parser returns None if x equals 0.", "x equals (0|zero)"),
    ("It costs about $0.0003 a question.", "It costs about 0.03 cents a question.", "0 03 cents"),
    ("The API call is wrapped by fetchJSON.", "The API call is wrapped by fetch jason.",
     "api call is wrapped by fetch (jason|json)"),
    ("Requests go to /api/v1/users/ with a POST.", "Requests go to slash API slash V 1 slash users with a POST.",
     r"slash a ?p ?i (slash )?v ?1 slash users"),
    ("It grows by 1.5MB a day.", "It grows by 1.5 megabytes a day.", "1 5 (mb|megabytes) a day"),
    ("Each lookup takes 250ms.", "Each lookup takes 250 milliseconds.", "250 (ms|milliseconds)"),
    ("See [the README](docs/README.md) first.", "See the read me first.", r"see the re[ae]d ?me first"),
    ("It fails at brain.py:42 every time.", "It fails at brain dot pie line 42 every time.",
     r"brain (dot )?(pi|py|pie) line 42"),
    ("Open localhost:8787 to see it.", "Open localhost port 8787 to see it.", "local ?host port 8787"),
    ("It returns dict[str, int] in the end.", "It returns dictionary of string and integer in the end.",
     "dictionary of string and integer"),
    ("Static analysis got 78% recall.",) * 2 + ("78 percent recall",),
    ("The server runs on port 8765.",) * 2 + ("port 8765",),
    ("The client speaks HTTP/2.",) * 2 + ("http ?(2|two|too)",),
    ("PyCG found it, and it runs in n8n.",) * 2 + (r"\bp[iy]e? c ?g found it and it runs in n ?8 ?n",),
]
WORDS_ONLY = [
    ("## Speed\n- It takes 1 MB\n```python\n__init__\n```",
     "Speed\nIt takes 1 megabyte\n\ninit"),
    ("SUBHI_SPEED=1.15, ~5 a day, .env, $0.01", "subhi speed equals 1.15, about 5 a day, dot ENV, 1 cent"),
    ("if x >= 3 && y != 4 -> stop", "if x at least 3 and y is not 4 to stop"),
    ("C# and issue #12, O(n^2)", "C sharp and issue number 12, O of n squared"),
]
UNTOUCHED = """It's 3:30, i.e. half past three, e.g. in the U.S. or the U.K., and/or at 5 p.m. today.
She paid $5.50, up 3-4% since 25/12/2026...and more.
GitHub, OpenAI, TraceWeave, an iPhone, eBay and McDonald's.
Well - yes -- no; wait...what? A 24/7 read/write job over TCP/IP: 1,500 of them.
In the 1990s, 90s music; a well-known, state-of-the-art idea (John's), with a Ph.D.
Jarvis says it's 0.78, or 78%, of the Q&A.
It dropped to -5 degrees. "Is that so?" No.5 did it!""".splitlines()


def words():
    for wrote, said, *_ in CASES + WORDS_ONLY:
        assert voice.aloud(wrote) == said, f"{wrote!r} is read as {voice.aloud(wrote)!r}, not {said!r}"
    for text in UNTOUCHED:
        assert voice.aloud(text) == text, f"{text!r} became {voice.aloud(text)!r}"
    print(f"words: {len(CASES + WORDS_ONLY)} read as they should be, {len(UNTOUCHED)} ordinary lines left alone")


def heard(exe, pcm):
    """What the transcriber writes, in lower case without punctuation. "1.2" becomes "1 2"."""
    x = np.frombuffer(pcm, "<i2").astype(float)
    k = np.arange(-48, 49)
    x = np.convolve(x, np.sinc(k * 0.6) * np.hamming(97) * 0.6, "same")  # nothing above 7.2 kHz, so that 24 kHz fits into 16
    x = np.concatenate([np.zeros(8000), np.interp(np.arange(0, len(x), 1.5), np.arange(len(x)), x), np.zeros(12000)])
    x = np.clip(x + np.random.default_rng(1).normal(0, 20, len(x)), -32768, 32767).astype("<i2")
    out = subprocess.run([exe, "Jarvis", "no-hints"], input=x.tobytes(), stdout=subprocess.PIPE, check=True).stdout
    text = " ".join(json.loads(line)["text"] for line in out.splitlines()).lower().replace("%", " percent")
    return " ".join(re.sub(r"[^a-z0-9]", " ", text).split())


def aloud():
    voice._speech("Hi.")  # loads it
    good, took = 0, []
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp, "ears")
        subprocess.run(["swiftc", "-parse-as-library", "-O", Path(__file__).with_name("ears.swift"), "-o", exe], check=True)
        for wrote, _, want in CASES:
            t = time.monotonic()
            pcm, rate = voice._speech(wrote)
            took.append(time.monotonic() - t)
            text = heard(exe, pcm)
            good += (ok := bool(re.search(want, text)))
            print("  ok   " if ok else "  WRONG", f"{wrote}  ->  {text}")
    print(f"voice: {good} of {len(CASES)} heard right, {statistics.median(took) * 1000:.0f} ms to voice one (median)")
    assert good >= len(CASES) - 5, "code no longer sounds right"  # the transcriber itself misses two or three


if __name__ == "__main__":
    words()
    if "voice" in sys.argv:
        aloud()
