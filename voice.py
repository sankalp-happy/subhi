"""Subhi's voice: Kokoro, running on the Mac."""
import re
from functools import lru_cache

import numpy as np

MODEL, VOICE, RATE = "mlx-community/Kokoro-82M-bf16", "bf_emma", 24000
SAY_AS = {"Subhi": "sˈʊbi"}  # words Kokoro gets wrong, as phonemes
SPELL_AS = [(r"gpt-oss-(\d+)b", r"G P T, O S S, \1 B"), (r"qwen3\.8-27b", "Kwen 3.8")]  # and names it runs together
_model = None


@lru_cache(maxsize=16)  # so stock phrases play at once
def speech(text):
    """Text to (Int16 mono PCM, sample rate). Call it from one thread only: MLX state belongs to its thread."""
    global _model
    if _model is None:
        from mlx_audio.tts.utils import load_model
        _model = load_model(MODEL)
    for name, spelling in SPELL_AS:
        text = re.sub(name, spelling, text, flags=re.I)
    for word, phonemes in SAY_AS.items():
        text = re.sub(rf"\b{word}\b", f"[{word}](/{phonemes}/)", text)
    audio = np.concatenate([np.asarray(r.audio).ravel() for r in
                            _model.generate(text=text, voice=VOICE, lang_code=VOICE[0])])
    loud = np.flatnonzero(np.abs(audio) > 0.01)
    audio = audio[max(loud[0] - RATE // 50, 0):]  # Kokoro opens with about 0.3 s of silence
    return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes(), RATE
