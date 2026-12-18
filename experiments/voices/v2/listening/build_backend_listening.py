"""Blind listening pack: the Qwen voice with its fast backend (faster-qwen3-tts) against the reference one
(qwen-tts alone). Live fluency, lot L2. Run with the project env:

    uv run python experiments/voices/v2/listening/build_backend_listening.py
    python3 experiments/voices/v2/listening/serve.py --port 8600     # then open it through the SSH tunnel
    python3 experiments/voices/v2/listening/analyze.py               # → results_l2-1.md

Ten real replies of the child (latency measurement, s01 Léo and s08 Emma), each rendered through the whole
chain (render_speech: native style, pauses re-timed to the engine's plan) by both backends, the same seed.
Clips are loudness-matched and renamed at random; the page shows them in a shuffled order. One model on the
GPU at a time: every reply with the reference backend, then every reply with the fast one.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from build_listening import SR, matched

from nichd_sim.delivery import Delivery, plan_speech
from nichd_sim.voice import QwenSpeaker, render_speech

VERSION = "l2-1"
BACKENDS = ["reference", "fast"]
# (child's voice, reply, delivery): replies said by the engine during the latency measurement, with pauses
# and fillers like the ones it plans.
REPLIES = [
    ("garcon_4_6", "Bonjour Claire.", Delivery(onset_ms=0)),
    ("garcon_4_6", "On a mangé un gâteau au chocolat. Puis j'ai eu un camion de pompiers en cadeau.",
     Delivery(onset_ms=0, pauses_ms=[500])),
    ("garcon_4_6", "j'étais au parc avec ma mamie, c'était au parc à côté de l'école", Delivery(onset_ms=0)),
    ("garcon_4_6", "y avait deux messieurs, Monsieur Bertin et un monsieur avec un blouson rouge, et ils criaient "
     "très fort", Delivery(onset_ms=0, pauses_ms=[700], fillers=1)),
    ("garcon_4_6", "le monsieur au blouson rouge a poussé Monsieur Bertin et Monsieur Bertin est tombé par terre",
     Delivery(onset_ms=0, pauses_ms=[600], fillers=1)),
    ("garcon_4_6", "j'ai eu peur et j'ai pleuré, après on est rentrés à la maison pour le goûter",
     Delivery(onset_ms=0, pauses_ms=[900], fillers=1, rate=0.9)),
    ("fille_7_9", "On est allés à la piscine avec la classe et j'ai fait le grand toboggan et j'étais avec ma "
     "copine Léa", Delivery(onset_ms=0, pauses_ms=[400])),
    ("fille_7_9", "je veux pas trop en parler", Delivery(onset_ms=0, pauses_ms=[800], fillers=1, rate=0.9)),
    ("fille_7_9", "c'était Karim, le copain de maman, qui était là", Delivery(onset_ms=0, pauses_ms=[1200], fillers=1)),
    ("fille_7_9", "c'était à la maison, dans la cuisine et j'avais renversé mon verre de jus d'orange et après "
     "Karim a crié très fort", Delivery(onset_ms=0, pauses_ms=[700, 900], fillers=1)),
]


def archive_previous() -> None:
    """Keep the previous pack's hidden key and ratings (design_<version>.json, ratings/<version>/). Refuses
    to overwrite a key it cannot name."""
    design = HERE / "design.json"
    if not design.exists():
        return
    old = json.loads(design.read_text(encoding="utf-8")).get("version")
    if old == VERSION:
        return
    if not old or (HERE / f"design_{old}.json").exists():
        raise SystemExit(f"design.json ({old or 'sans version'}) : archivez-le à la main avant de construire {VERSION}")
    shutil.move(design, HERE / f"design_{old}.json")
    (HERE / "ratings" / old).mkdir(parents=True, exist_ok=True)
    for f in (HERE / "ratings").glob("*.json"):
        shutil.move(f, HERE / "ratings" / old / f.name)


def render_all(backend: str) -> dict[int, object]:
    os.environ["NICHD_QWEN_BACKEND"] = backend
    out, speakers = {}, {}
    try:
        for i, (voice, text, d) in enumerate(REPLIES):
            if voice not in speakers:
                first = next(iter(speakers.values()), None)
                speakers[voice] = QwenSpeaker(voice, share_with=first)
            sp = speakers[voice]
            out[i] = render_speech(plan_speech(text, d), sp, d).audio.trimmed()
            assert sp.backend == backend, (sp.backend, backend)
            print(backend, i, f"{out[i].duration_ms} ms", file=sys.stderr, flush=True)
    finally:
        next(iter(speakers.values())).close()  # one shared worker: the GPU is freed before the next backend
    return out


def main() -> None:
    archive_previous()
    audio = {b: render_all(b) for b in BACKENDS}
    clips_dir = HERE / "clips"
    clips_dir.mkdir(exist_ok=True)
    for old in clips_dir.glob("*.wav"):
        old.unlink()
    rng = random.Random(20261208)
    design = {"version": VERSION, "clips": {}}
    groups = []
    for i, (voice, text, _) in enumerate(REPLIES):
        clips = []
        for b in BACKENDS:
            name = f"x{rng.randrange(16 ** 6):06x}"
            matched(audio[b][i]).write_wav(clips_dir / f"{name}.wav")
            design["clips"][name] = {"variant": b, "reply": f"r{i:02d}"}
            clips.append(name)
        rng.shuffle(clips)
        groups.append({"id": f"r{i:02d}", "title": f"Réponse {i + 1} ({voice.replace('_', ' ')})", "text": text,
                       "clips": clips})
    (HERE / "tasks.json").write_text(json.dumps({"version": VERSION, "groups": groups}, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
    (HERE / "design.json").write_text(json.dumps(design, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(groups)} réponses × {len(BACKENDS)} → {clips_dir}", file=sys.stderr)


if __name__ == "__main__":
    main()
