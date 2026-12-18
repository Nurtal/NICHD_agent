"""Live avatar (lot L3): one interview over a WebSocket, offline (manual classifier, template realizer)."""

from __future__ import annotations

import json
import shutil
import socket
import threading
import time
import urllib.request

import pytest
from doubles import ROOT, S01

from nichd_sim.classifiers.manual import ManualClassifier
from nichd_sim.cli import AVATAR_DIR, main
from nichd_sim.delivery import ChunkKind
from nichd_sim.live import LiveError, LiveRoom, create_app
from nichd_sim.performance import SessionPerformance
from nichd_sim.realization import TemplateRealizer
from nichd_sim.replay import find_scenario, load_log, replay
from nichd_sim.scenario import load_scenario
from nichd_sim.session import Session
from nichd_sim.voice import Audio
from nichd_sim.voice.render import RenderedSpeech, Span

S08 = ROOT / "scenarios" / "s08_violences_maison_secret.yaml"
TURNS = [{"type": "say", "text": "[soutien] Bonjour Emma, je m'appelle Claire."},
         {"type": "say", "text": "[inv] Raconte-moi tout ce qui s'est passé."},
         {"type": "wait"},
         {"type": "say", "text": "[dir:hors] Qui était à la maison ?"}]


def room_for(path, tmp_path, seed=3) -> LiveRoom:
    session = Session(load_scenario(path), ManualClassifier(), TemplateRealizer(), seed=seed)
    return LiveRoom(session, tmp_path / f"live-{session.log.session_id}")


def test_a_live_interview_sends_each_turn_and_never_leaks_the_counter(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    room = room_for(S08, tmp_path)
    hello = room.hello()
    assert hello["child"] == {"name": "Emma", "age": 8} and hello["coaching"]["facts_hidden"]
    assert hello["voice"] is False and hello["listen"] is False
    steps, turns = [], []
    for msg in TURNS:
        (out,) = room.handle(msg, steps.append)
        assert out["type"] == "turn"
        turns.append(out)
    assert [t["turn"]["turn"] for t in turns] == [1, 2, 3, 4]
    assert turns[2]["coaching"]["tag"]["label"] == "attente"
    assert all(t["coaching"]["facts_found"] is None for t in turns)  # `? / N`: hidden facts, no live counter
    assert all(t["turn"]["timing"] == "estimated" for t in turns)  # no voice: estimated timeline
    assert {"classify", "decided", "done"} <= {s["step"] for s in steps}
    for t in turns:
        assert [(room.out / "debug" / m).exists() for m in t["maps"]] == [True] * 3

    (debrief,) = room.handle({"type": "end"}, steps.append)
    assert debrief["type"] == "debrief" and debrief["debrief"]["facts_total"] > 0
    with pytest.raises(LiveError, match="terminé"):
        room.handle({"type": "wait"}, steps.append)

    # the live directory is an ordinary export, and the log replays identically
    perf = SessionPerformance.model_validate_json((room.out / "performance.json").read_text(encoding="utf-8"))
    assert [t.turn for t in perf.turns] == [1, 2, 3, 4]
    assert (room.out / "coaching.json").exists() and (room.out / "debug" / "maps.json").exists()
    log = load_log(next(room.out.glob("session_*.json")))
    assert replay(log, find_scenario(log)).identical


def test_without_hidden_facts_the_counter_moves_live(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    room = room_for(S01, tmp_path)
    (out,) = room.handle({"type": "say", "text": "[inv] Raconte-moi tout ce qui s'est passé au parc."}, lambda m: None)
    assert isinstance(out["coaching"]["facts_found"], int)


def test_bad_messages_are_reported(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    room = room_for(S01, tmp_path)
    for msg, error in [({"type": "say", "text": "  "}, "vide"), ({"type": "audio", "data": ""}, "micro"),
                       ({"type": "danse"}, "inconnu")]:
        with pytest.raises(LiveError, match=error):
            room.handle(msg, lambda m: None)


def test_compute_time_is_taken_from_the_planned_silence_only():
    sr = 1000  # one sample per millisecond
    r = RenderedSpeech(Audio(sr, Audio.silence(sr, 1500).samples + Audio.silence(sr, 800).samples),
                       [Span(ChunkKind.SILENCE, 0, 1500), Span(ChunkKind.SPEECH, 1500, 2300, "oui")])
    late = r.started_late(600)
    assert late.onset_ms == 900 and late.audio.duration_ms == 1700
    assert late.timeline[-1] == Span(ChunkKind.SPEECH, 900, 1700, "oui")
    very_late = r.started_late(5000)  # longer than the silence: the speech is never cut
    assert very_late.onset_ms == 0 and very_late.audio.duration_ms == 800
    assert r.started_late(0) is r


# -- over the WebSocket ---------------------------------------------------------------------


@pytest.fixture
def server(tmp_path, monkeypatch):
    import uvicorn

    monkeypatch.chdir(ROOT)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(lambda: room_for(S08, tmp_path), AVATAR_DIR, tmp_path)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield port, tmp_path
    srv.should_exit = True
    thread.join(timeout=10)


def test_websocket_interview_end_to_end(server):
    from websockets.sync.client import connect

    port, files = server
    page = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode()
    assert 'src="main.js"' in page and 'id="livebar"' in page
    with connect(f"ws://127.0.0.1:{port}/live") as ws:
        hello = json.loads(ws.recv(timeout=10))
        assert hello["type"] == "hello" and hello["live_format"] == 1
        with connect(f"ws://127.0.0.1:{port}/live") as other:  # one interview at a time
            assert json.loads(other.recv(timeout=10))["type"] == "error"
        got = []
        for msg in TURNS[:3]:
            ws.send(json.dumps(msg))
            while (m := json.loads(ws.recv(timeout=30)))["type"] == "step":
                got.append(m["step"])
            assert m["type"] == "turn", m
        assert "classify" in got
        map_url = f"http://127.0.0.1:{port}{hello['files']}debug/{m['maps'][0]}"
        assert urllib.request.urlopen(map_url).read().startswith(b"<svg")
        ws.send(json.dumps({"type": "end"}))
        debrief = json.loads(ws.recv(timeout=30))
        assert debrief["type"] == "debrief"
    assert len(list(files.glob("live-*/session_*.json"))) == 1


def test_live_command_rejects_a_missing_scenario(tmp_path):
    assert main(["live", str(tmp_path / "absent.yaml")]) == 2


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent")
def test_a_recorded_utterance_is_decoded_transcribed_and_played(tmp_path, monkeypatch):
    import base64
    import subprocess

    from nichd_sim.voice import ToneSpeaker
    from nichd_sim.voice.listener import Transcript

    monkeypatch.chdir(ROOT)
    wav = ToneSpeaker().synthesize("bonjour").write_wav(tmp_path / "say.wav")
    webm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(wav), "-c:a", "libopus", "-f", "webm", "pipe:1"],
                          capture_output=True, check=True).stdout  # what the browser's MediaRecorder sends

    class Listener:
        heard = None

        def transcribe(self, audio, *, prompt=None):
            Listener.heard = audio
            return Transcript("[soutien] Bonjour Léo.", [])

    session = Session(load_scenario(S01), ManualClassifier(), TemplateRealizer(), seed=1)
    room = LiveRoom(session, tmp_path / "live", listener=Listener())
    assert room.hello()["listen"] is True
    sent = []
    (out,) = room.handle({"type": "audio", "data": base64.b64encode(webm).decode()}, sent.append)
    assert Listener.heard.sample_rate == 16000 and Listener.heard.duration_ms > 100
    assert sent[0] == {"type": "heard", "text": "[soutien] Bonjour Léo."}
    assert out["type"] == "turn" and out["coaching"]["tag"]["label"] == "soutien"
    with pytest.raises(LiveError, match="illisible"):
        room.handle({"type": "audio", "data": base64.b64encode(b"pas un son").decode()}, sent.append)
