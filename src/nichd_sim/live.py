"""Live avatar: the learner talks to the child avatar, turn by turn, over a WebSocket (ADR 0004, milestone
« en direct »; live fluency plan, lot L3).

`LiveRoom` is one interview, independent of the transport: a message in (`say`, `audio`, `wait`, `end`), messages
out. `create_app` serves the avatar front (avatar/, `?live=1`) and the WebSocket `/live` on one port, on localhost.

Protocol (JSON, `live_format` 1):

    client → {"type": "say", "text": "…"}            the learner's utterance, typed
             {"type": "audio", "data": "<base64>"}     or recorded (push-to-talk, any format ffmpeg reads)
             {"type": "wait"}                          lets the silence run on (wait turn)
             {"type": "end"}
    server → {"type": "hello", child, scenario_id, session_id, coaching: {phases, facts_total, facts_hidden},
              wait_turn_ms, voice, listen}
             {"type": "heard", "text"}                 transcript of a recorded utterance
             {"type": "step", "step"}                  progress of the turn (dev view): classify, classified, decided…
             {"type": "turn", turn, coaching, maps}    the usual contract (TurnPerformance), this turn's follow-up
                                                       entry only, the system map's three images (debug channel)
             {"type": "debrief", debrief, export}      at the end: the debrief, and the export directory
             {"type": "error", "message"}

The live counter never leaks: only the current turn's follow-up entry is sent (`? / N` on scenarios with
hidden facts), the debrief at the end. The directory of a live interview (`avatar_sessions/live-<session>/`) is an
ordinary export: session log, performance.json, coaching.json, audio and maps — `nichd-sim avatar` replays it.
"""

from __future__ import annotations

import base64
import json
import subprocess
import time
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any

from nichd_sim.coaching import build_coaching, write_coaching
from nichd_sim.performance import Child, SessionPerformance, TurnPerformance, build_turn, write_session
from nichd_sim.scenario import Scenario
from nichd_sim.session import PhaseViolation, Session, StepListener, TurnResult

LIVE_FORMAT = 1


class LiveError(RuntimeError):
    pass


def decode_audio(data: bytes, sample_rate: int = 16000) -> Any:
    """A browser recording (webm/opus, ogg, wav…) → mono 16-bit PCM, through ffmpeg."""
    from nichd_sim.voice import Audio

    try:
        out = subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le",
             "pipe:1"], input=data, capture_output=True, check=True, timeout=60,
        ).stdout
    except (OSError, subprocess.SubprocessError) as e:
        raise LiveError(f"enregistrement illisible ({e})") from e
    samples = array("h")
    samples.frombytes(out[: len(out) // 2 * 2])
    return Audio(sample_rate, samples)


class LiveRoom:
    """One live interview. `speaker` (child voice) and `listener` (Whisper) are optional: without a speaker the
    timeline is estimated from the text, without a listener only typed utterances are accepted."""

    def __init__(self, session: Session, out_dir: str | Path, *, speaker=None, listener=None, maps: bool = True):
        self.session = session
        self.scenario: Scenario = session.scenario
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.speaker = speaker
        self.listener = listener
        self.maps = maps
        self.turns: list[TurnPerformance] = []
        self.violations: list[PhaseViolation] = []
        """Phase violations as detected turn by turn (the log only gets them at the end)."""
        self.map_index: dict[str, list[str]] = {}
        self.ended = False

    @property
    def session_id(self) -> str:
        return self.session.log.session_id

    def hello(self) -> dict:
        p = self.scenario.child_profile
        coaching = build_coaching(self.session.log, self.scenario)
        return {
            "type": "hello", "live_format": LIVE_FORMAT, "session_id": self.session_id,
            "scenario_id": self.scenario.id, "child": {"name": p.name, "age": p.age},
            "coaching": {"phases": [x.model_dump(mode="json") for x in coaching.phases],
                         "facts_total": coaching.facts_total, "facts_hidden": coaching.facts_hidden},
            "wait_turn_ms": self.session.params["wait_turn_ms"],
            "voice": self.speaker is not None, "listen": self.listener is not None,
            "files": f"/live/files/{self.out.name}/",
        }

    # -- messages ----------------------------------------------------------------------

    def handle(self, msg: dict, emit: Callable[[dict], None]) -> list[dict]:
        """One client message → the messages to send back (`emit` sends progress right away)."""
        if self.ended:
            raise LiveError("l'entretien est terminé")
        kind = msg.get("type")
        started = time.perf_counter()
        on_step: StepListener = lambda step, data: emit({"type": "step", "step": step})  # noqa: E731
        if kind == "say":
            text = str(msg.get("text", "")).strip()
            if not text:
                raise LiveError("énoncé vide")
            return [self._turn(self.session.turn(text, on_step=on_step), started)]
        if kind == "audio":
            if self.listener is None:
                raise LiveError("pas de micro : serveur lancé sans --voice (Whisper)")
            text = self.listener.transcribe(decode_audio(base64.b64decode(msg.get("data", "")))).text.strip()
            emit({"type": "heard", "text": text})
            if not text:
                raise LiveError("rien entendu : réessayez")
            return [self._turn(self.session.turn(text, on_step=on_step), started)]
        if kind == "wait":
            return [self._turn(self.session.wait(on_step=on_step), started)]
        if kind == "end":
            return [self.end()]
        raise LiveError(f"message inconnu : {kind!r}")

    def _turn(self, result: TurnResult, started: float) -> dict:
        record = self.session.log.turns[-1]
        self.violations += result.violations
        rendered, audio = None, None
        if self.speaker is not None and result.response.strip():
            from nichd_sim.voice import render_speech

            rendered = render_speech(result.speech_plan, self.speaker, result.decision.delivery)
            # the compute time is spent inside the child's planned silence, not added to it (lot L2)
            rendered = rendered.started_late(round(1000 * (time.perf_counter() - started)))
            audio = f"turn_{record.index:03d}.wav"
            rendered.audio.write_wav(self.out / audio)
        perf = build_turn(record, rendered, audio)
        self.turns.append(perf)
        log = self.session.log.model_copy(update={"phase_violations": list(self.violations)})
        coaching = build_coaching(log, self.scenario).turns[-1]
        maps = self._maps(record) if self.maps else []
        return {"type": "turn", "turn": perf.model_dump(mode="json"), "coaching": coaching.model_dump(mode="json"),
                "maps": maps}

    def _maps(self, record) -> list[str]:
        from nichd_sim.ui.flow_view import render_svg, turn_stages

        debug = self.out / "debug"
        debug.mkdir(exist_ok=True)
        names = []
        stages = turn_stages(record, self.violations, self.scenario.deception is not None)
        for k, (state, fresh) in enumerate(stages, 1):
            name = f"map_{record.index:03d}_{k}.svg"
            (debug / name).write_text(render_svg(state, fresh), encoding="utf-8")
            names.append(name)
        self.map_index[str(record.index)] = names
        return names

    def end(self) -> dict:
        """End the interview: log, performance.json, coaching.json (and the maps' index) in the export directory."""
        if self.ended:
            raise LiveError("l'entretien est déjà terminé")
        self.ended = True
        log = self.session.end()
        self.session.write_log(self.out)
        p = self.scenario.child_profile
        write_session(SessionPerformance(session_id=log.session_id, scenario_id=self.scenario.id,
                                         child=Child(name=p.name, age=p.age), turns=self.turns), self.out)
        coaching = build_coaching(log, self.scenario)
        write_coaching(coaching, self.out)
        if self.map_index:
            (self.out / "debug" / "maps.json").write_text(json.dumps(self.map_index, indent=1), encoding="utf-8")
        return {"type": "debrief", "debrief": coaching.debrief.model_dump(mode="json"), "export": str(self.out)}


# -- server ------------------------------------------------------------------------------


def create_app(make_room: Callable[[], LiveRoom], avatar_dir: str | Path, files_dir: str | Path):
    """The avatar front and the WebSocket on one port. One interview per connection; turns run one at a time
    in a worker thread (the models are not thread-safe), their progress is pushed as it happens."""
    import anyio
    from starlette.applications import Starlette
    from starlette.routing import Mount, WebSocketRoute
    from starlette.staticfiles import StaticFiles
    from starlette.websockets import WebSocket, WebSocketDisconnect

    lock = anyio.Lock()

    async def live(ws: WebSocket) -> None:
        await ws.accept()
        if lock.locked():
            await ws.send_json({"type": "error", "message": "un entretien est déjà en cours sur ce serveur"})
            await ws.close()
            return
        async with lock:
            room = await anyio.to_thread.run_sync(make_room)
            await ws.send_json(room.hello())

            def emit(msg: dict) -> None:  # from the worker thread
                anyio.from_thread.run(ws.send_json, msg)

            try:
                while True:
                    msg = await ws.receive_json()
                    try:
                        out = await anyio.to_thread.run_sync(room.handle, msg, emit)
                    except Exception as e:  # noqa: BLE001 — report and keep the interview going
                        out = [{"type": "error", "message": str(e) or type(e).__name__}]
                    for m in out:
                        await ws.send_json(m)
            except WebSocketDisconnect:
                pass
            finally:
                if not room.ended and room.session.log.turns:  # closed tab: keep what was said
                    await anyio.to_thread.run_sync(room.end)

    return Starlette(routes=[
        WebSocketRoute("/live", live),
        Mount("/live/files", StaticFiles(directory=str(files_dir)), name="files"),
        Mount("/", StaticFiles(directory=str(avatar_dir), html=True), name="avatar"),
    ])
