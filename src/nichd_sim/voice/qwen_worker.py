"""Qwen3-TTS worker — runs in Qwen's own venv, NOT in the project's (see experiments/voices/README.md).

Standalone script (no nichd_sim import). Protocol: one JSON request per stdin line, one JSON
response per stdout line.

    {"text": "Euh… il m'a attrapé le bras.", "ref_audio": "/…/fille_7_9.flac", "ref_text": "…",
     "seed": 123, "rate": 0.9}
    → {"sample_rate": 24000, "audio": "<base64 int16 PCM>", "backend": "fast"}
    {"warmup": true, "ref_audio": "…", "ref_text": "…"}   (load the model and the voice ahead of the interview)
    → {"ready": true, "backend": "fast"}

The whole reply is said in one go by Qwen3-TTS Base, cloning a child voice designed from a text
description (synthetic: no real child, ADR 0002). Pauses and fillers are written in the text (« … »,
« euh… »); the caller re-times the pauses to the engine's plan. `rate` ≠ 1 stretches the audio, pitch
kept. Turing GPUs have no bf16: float16.

Backend ($NICHD_QWEN_BACKEND): `fast` = faster-qwen3-tts (same model and weights, decoding replayed from
captured CUDA graphs, ~6× faster: 0.4 s of compute per second of speech on a TITAN RTX instead of 2.5 s, see
docs/evaluations/latence.md); `reference` = qwen-tts alone; `auto` (default) = `fast` when installed on a GPU.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import warnings

warnings.filterwarnings("ignore")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import numpy as np
import torch

MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"


def _backend() -> str:
    wanted = os.environ.get("NICHD_QWEN_BACKEND", "auto")
    if wanted not in ("auto", "fast", "reference"):
        raise ValueError(f"NICHD_QWEN_BACKEND={wanted!r} : auto, fast ou reference")
    if wanted == "auto":
        try:
            import faster_qwen3_tts  # noqa: F401
        except ImportError:
            return "reference"
        return "fast" if torch.cuda.is_available() else "reference"
    return wanted


def _load():
    """(model, prompt factory, backend name). Both models share `generate_voice_clone`."""
    backend = _backend()
    if backend == "fast":
        from faster_qwen3_tts import FasterQwen3TTS

        model = FasterQwen3TTS.from_pretrained(MODEL, device="cuda", dtype=torch.float16, attn_implementation="sdpa")
        return model, model.model.create_voice_clone_prompt, backend
    from qwen_tts import Qwen3TTSModel

    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if device != "cpu" else torch.float32
    model = Qwen3TTSModel.from_pretrained(MODEL, device_map=device, dtype=dtype, attn_implementation="sdpa")
    return model, model.create_voice_clone_prompt, backend


def _stretch(audio: np.ndarray, rate: float) -> np.ndarray:
    if abs(rate - 1.0) < 1e-3 or not len(audio):
        return audio
    import librosa

    return librosa.effects.time_stretch(audio, rate=rate).astype(np.float32)


def _pcm(audio: np.ndarray) -> str:
    return base64.b64encode((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()).decode()


def main() -> None:
    model, make_prompt, backend, prompts = None, None, None, {}
    real_stdout = sys.stdout
    sys.stdout = sys.stderr  # the model's own prints must not corrupt the protocol
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            if model is None:
                model, make_prompt, backend = _load()
            key = (req["ref_audio"], req["ref_text"])
            if key not in prompts:  # one clone prompt per voice, reused for every reply
                prompts[key] = make_prompt(ref_audio=req["ref_audio"], ref_text=req["ref_text"])
            torch.manual_seed(int(req.get("seed", 0)))
            # the warm-up says one word: the fast backend captures its CUDA graphs on the first reply
            text = "Oui." if req.get("warmup") else req["text"]
            wavs, sr = model.generate_voice_clone(text=text, language="French", voice_clone_prompt=prompts[key])
            if req.get("warmup"):
                resp = {"ready": True, "backend": backend}
            else:
                audio = _stretch(np.asarray(wavs[0], dtype=np.float32), float(req.get("rate", 1.0)))
                resp = {"sample_rate": int(sr), "audio": _pcm(audio), "backend": backend}
        except Exception as e:  # noqa: BLE001 — report and keep serving
            resp = {"error": f"{type(e).__name__}: {e}"}
        real_stdout.write(json.dumps(resp) + "\n")
        real_stdout.flush()


if __name__ == "__main__":
    main()
