"""Jarvis's voice: Kokoro, running on the Mac."""
import asyncio, contextlib, io, logging, os, re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import brain

MODEL, RATE = "mlx-community/Kokoro-82M-bf16", 24000
VOICE = brain.setting("SUBHI_VOICE", "bf_emma")  # the first letter is the accent: a for American, b for British
try:
    SPEED = float(brain.setting("SUBHI_SPEED", 1))
except ValueError:
    raise SystemExit("SUBHI_SPEED in .env must be a number, like 1.15") from None
SAY_AS = {"Jarvis": "sˈʊbi", "async": "ˈAsɪŋk", "AWS": "ˌAdˌʌbᵊljuːˈɛs"}  # words Kokoro gets wrong, as phonemes
# The same, spelled the way they sound. Whole words in any case, so nothing here may be an ordinary English word
SOUNDS = {"py": "pie", "pypi": "pie P I", "pytest": "pie test", "json": "jason", "jsonl": "jason L", "yaml": "yammel",
          "yml": "yammel", "toml": "tommel", "readme": "read me", "sqlite": "sequel light", "str": "string", "src": "source",
          "sys": "siss", "env": "ENV", "dict": "dictionary", "int": "integer", "kwargs": "keyword args",
          "stdin": "standard in", "stdout": "standard out", "stderr": "standard error"}
INITIALS = set("ai api ci cli cpu gpu id io ip os ui url utf uuid".split())  # in capitals, Kokoro spells them out
UNITS = {"KB": "kilobyte", "MB": "megabyte", "GB": "gigabyte", "TB": "terabyte", "ms": "millisecond"}
SPELL_AS = [(re.compile(p, re.M), r) for p, r in [  # in this order
    # Markdown that slipped through
    (r"^\s*(?:#+|[-*+])\s+|^```\w*$|^[-=*_]{3,}$", ""),
    (r"!?\[([^\]]+)\]\([^)\s]*\)", r"\1"), (r"(?<=\d) \* (?=\d)", " times "), (r"[`*]+", ""),
    # Names Kokoro runs together
    (r"(?i)\bgpt-oss-(\d+)b", r"G P T, O S S, \1 B"), (r"(?i)\bqwen3\.8-27b", "Kwen 3.8"), (r"\b([CF])#", r"\1 sharp"),
    # Links, addresses, versions, places in a file
    (r"\bhttps?://(?:www\.)?([^\s?#]*[\w/])(?:[?#][^\s),]*\w)?", r"\1"),
    (r"([a-z]|\.\d+):(\d{4,5})\b", r"\1 port \2"),
    (r"(\.[a-z]{1,4}):(\d+)\b", r"\1 line \2"), (r"\b(?:[Vv]ersion )?v(?=\d+\.\d)", "version "),
    (r"(?<![\w.])\d+(?:\.\d+){2,}(?![\w.]*\w)", lambda m: m[0].replace(".", " dot ")),
    # Amounts
    (r"(?:\babout )?~(?=\$?\d)", "about "), (r"#(?=\d)", "number "), (r"(\.\d+)s\b", r"\1 seconds"),
    (r"\$(0\.0\d+)", lambda m: f"{float(m[1]) * 100:g} cents"), (r"(?<![\d.])1 cents", "1 cent"),
    (r"([\d.,]*\d) ?(KB|MB|GB|TB|ms)\b", lambda m: f"{m[1]} {UNITS[m[2]]}{'s' * (m[1] != '1')}"),
    # Bits of code
    (r"\bO\(([^)]*)\)", r"O of \1"), (r"²|\^2\b", " squared"), (r"(?<=\w)\(\)|\[\]", ""),
    (r"(\w)\[([^\]]+)\]", lambda m: f"{m[1]} of {m[2].replace(',', ' and')}"),
    (r"(?<!\S)--(?=\w)", "dash dash "), (r"(?<!\S)-(?=[A-Za-z]\b)", "dash "),
    (r"\s*!==?\s*", " is not "), (r"\s*(?:>=|≥)\s*", " at least "), (r"\s*(?:<=|≤)\s*", " at most "),
    (r"\s*(?:->|=>|→)\s*", " to "), (r"\s*={2,3}\s*|(?<=\w)=(?=\S)| = ", " equals "),
    (r"\s*&&\s*", " and "), (r"\s*\|\|\s*", " or "),
    (r" > ", " is more than "), (r" < ", " is less than "), (r"[{}<>|\\]+", " "),
]]
# a_b, _a, a.bc (but not "e.g." or 1.5), .env, /a, ~/a and aB (but not iPhone)
CODE = re.compile(r"\w_\w|^_|\w\.[A-Za-z_]{2}|^\.[A-Za-z]|^(?:~|\.{1,2})?/\w|(?<![A-Za-z])[a-z]{2,}[A-Z]")
MOUTH = ThreadPoolExecutor(1)  # MLX state belongs to the thread that made it, so every call shares this one
_model, _ready = None, {}


def _part(m):
    """One word of a name in code. Capitals make Kokoro spell it out, which is all it can do without a vowel."""
    word = m[0].lower()
    if word in SOUNDS or word not in INITIALS and re.search("[aeiouy]", word):
        return word
    return word.upper()


def _name(m):
    """TW_TIMEOUT -> TW timeout, ~/a/b.txt -> home slash a slash b dot TXT. Anything else is left as it is."""
    if not CODE.search(m[0]):
        return m[0]
    name = re.sub(r"^~", "home", m[0]).rstrip("/")
    name = re.sub(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", lambda p: f" {_part(p)} ", name)  # also splits aB and a1
    name = name.replace("/", " slash ").replace(".", " dot ")
    return " ".join(re.sub(r"[_~-]+", " ", name).split())


def aloud(text):
    """The text as it should be said. Changes only what looks like code or Markdown; ordinary English stays as it is."""
    for pattern, spelling in SPELL_AS:
        text = pattern.sub(spelling, text)
    text = re.sub(r"[\w./~-]*[\w/]", _name, text)
    return re.sub(r"\w+", lambda m: SOUNDS.get(m[0].lower(), m[0]), text).strip()


def _speech(text):
    global _model
    if text in _ready:
        return _ready[text]
    if _model is None:
        # Once downloaded, never go online for it again. The library reads this as it is imported
        saved = Path(os.environ.get("HF_HOME", "~/.cache/huggingface")).expanduser() / "hub" / f"models--{MODEL.replace('/', '--')}"
        if any(any(s.glob(f"voices/{VOICE}*")) and any(s.glob("*.safetensors")) for s in saved.glob("snapshots/*")):
            os.environ |= {"HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1"}
        logging.getLogger("phonemizer").disabled = True  # it warns about every odd word, and resets its own level
        with contextlib.redirect_stdout(io.StringIO()):
            from mlx_audio.tts.utils import load_model
            _model = load_model(MODEL)
            list(_model.generate(text="Hi.", voice=VOICE, lang_code=VOICE[0]))  # loads the rest
    text = aloud(text)
    for word, phonemes in SAY_AS.items():
        text = re.sub(rf"\b{word}\b", f"[{word}](/{phonemes}/)", text, flags=re.I)
    audio = np.concatenate([np.zeros(1), *(np.asarray(r.audio).ravel() for r in
                                           _model.generate(text=text, voice=VOICE, speed=SPEED, lang_code=VOICE[0]))])
    loud = np.flatnonzero(np.abs(audio) > 0.01)
    # Kokoro opens with about 0.3 s of silence and ends with 0.6. The next piece waits for that, so keep only a natural pause
    pause = 0.25 if text.rstrip()[-1:] in ".!?" else 0.08
    audio = audio[max(loud[0] - RATE // 50, 0):loud[-1] + int(pause * RATE)] if loud.size else np.zeros(RATE // 10)
    return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes(), RATE


async def speech(text):
    """Text to (Int16 mono PCM, sample rate)."""
    return await asyncio.get_running_loop().run_in_executor(MOUTH, _speech, text)


async def prepare(text):
    """Keep a stock phrase, so that it plays at once in every call."""
    _ready[text] = await speech(text)


def loaded():
    return _model is not None
