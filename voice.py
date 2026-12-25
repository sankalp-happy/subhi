"""Subhi's voice: Kokoro, running on the Mac."""
import asyncio, contextlib, io, logging, os, re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import brain

MODEL, RATE = "mlx-community/Kokoro-82M-bf16", 24000
VOICE = brain.setting("SUBHI_VOICE", "bf_emma")  # the first letter is the accent: a for American, b for British
SPEED = float(brain.setting("SUBHI_SPEED", 1))
SAY_AS = {"Subhi": "sˈʊbi"}  # words Kokoro gets wrong, as phonemes
SPELL_AS = [(r"gpt-oss-(\d+)b", r"G P T, O S S, \1 B"), (r"qwen3\.8-27b", "Kwen 3.8")]  # and names it runs together
MOUTH = ThreadPoolExecutor(1)  # MLX state belongs to the thread that made it, so every call shares this one
_model, _ready = None, {}


def _speech(text):
    global _model
    if text in _ready:
        return _ready[text]
    if _model is None:
        # Once downloaded, never go online for it again. The library reads this as it is imported
        saved = Path(os.environ.get("HF_HOME", "~/.cache/huggingface")).expanduser() / "hub" / f"models--{MODEL.replace('/', '--')}"
        if any(any(s.glob(f"voices/{VOICE}*")) and any(s.glob("*.safetensors")) for s in saved.glob("snapshots/*")):
            os.environ |= {"HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1"}
        logging.getLogger("phonemizer").setLevel(logging.ERROR)
        with contextlib.redirect_stdout(io.StringIO()):
            from mlx_audio.tts.utils import load_model
            _model = load_model(MODEL)
            list(_model.generate(text="Hi.", voice=VOICE, lang_code=VOICE[0]))  # loads the rest
    for name, spelling in SPELL_AS:
        text = re.sub(name, spelling, text, flags=re.I)
    for word, phonemes in SAY_AS.items():
        text = re.sub(rf"\b{word}\b", f"[{word}](/{phonemes}/)", text)
    audio = np.concatenate([np.zeros(1), *(np.asarray(r.audio).ravel() for r in
                                           _model.generate(text=text, voice=VOICE, speed=SPEED, lang_code=VOICE[0]))])
    loud = np.flatnonzero(np.abs(audio) > 0.01)
    # Kokoro opens with about 0.3 s of silence and ends with 0.6. The next piece waits for that, so keep only a natural pause
    pause = 0.25 if text.rstrip()[-1:] in ".!?" else 0.08
    audio = audio[max(loud[0] - RATE // 50, 0):loud[-1] + int(pause * RATE)] if loud.size else audio[:0]
    return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes(), RATE


async def speech(text):
    """Text to (Int16 mono PCM, sample rate)."""
    return await asyncio.get_running_loop().run_in_executor(MOUTH, _speech, text)


async def prepare(text):
    """Keep a stock phrase, so that it plays at once in every call."""
    _ready[text] = await speech(text)


def loaded():
    return _model is not None
