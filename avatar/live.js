// Live mode (?live=1, served by `nichd-sim live`): the learner types or speaks, the server plays the turn and sends
// it back (protocol in src/nichd_sim/live.py). This file is the transport and the input bar; main.js plays turns.

const STEP_LABEL = {
  classify: "classification…", classified: "décision…", decided: "réponse…", realize: "réponse…",
  filtered: "voix…", fallback: "réponse de repli…", done: "voix…",
};

export class LiveLink {
  /** Opens the WebSocket and resolves with the server's `hello`. */
  static async open(handlers) {
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/live`);
    const link = new LiveLink(ws, handlers);
    link.hello = await new Promise((resolve, reject) => {
      ws.onmessage = (e) => {
        const m = JSON.parse(e.data);
        if (m.type === "hello") resolve(m);
        else reject(new Error(m.message || "réponse inattendue du serveur"));
      };
      ws.onerror = () => reject(new Error("serveur injoignable (nichd-sim live ?)"));
    });
    ws.onmessage = (e) => link.receive(JSON.parse(e.data));
    ws.onclose = () => handlers.onClose?.();
    return link;
  }

  constructor(ws, handlers) {
    this.ws = ws;
    this.h = handlers;
    this.busy = false;
  }

  send(msg) {
    if (this.busy || this.ws.readyState !== WebSocket.OPEN) return false;
    this.busy = true;
    this.ws.send(JSON.stringify(msg));
    this.h.onBusy?.(true, msg);
    return true;
  }

  receive(m) {
    if (m.type === "step") return this.h.onStep?.(m.step, STEP_LABEL[m.step] || m.step);
    if (m.type === "heard") return this.h.onHeard?.(m.text);
    this.busy = false;
    this.h.onBusy?.(false, m);
    if (m.type === "turn") this.h.onTurn?.(m);
    else if (m.type === "debrief") this.h.onDebrief?.(m);
    else if (m.type === "error") this.h.onError?.(m.message);
  }
}

/** Push-to-talk: records while the button is held, sends the recording (base64) on release. */
export class PushToTalk {
  constructor(button, onAudio, onError) {
    this.button = button;
    this.onAudio = onAudio;
    this.onError = onError;
    this.recorder = null;
    button.addEventListener("pointerdown", (e) => { e.preventDefault(); this.start(); });
    for (const ev of ["pointerup", "pointerleave", "pointercancel"]) button.addEventListener(ev, () => this.stop());
  }

  async start() {
    if (this.recorder || this.button.disabled) return;
    try {
      this.stream ??= await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      this.onError(`micro indisponible : ${e.message}`);
      return;
    }
    const chunks = [];
    this.recorder = new MediaRecorder(this.stream);
    this.recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    this.recorder.onstop = async () => {
      const blob = new Blob(chunks, { type: this.recorder?.mimeType || "audio/webm" });
      this.recorder = null;
      this.button.classList.remove("on");
      if (blob.size < 2000) return; // a click, not an utterance
      const bytes = new Uint8Array(await blob.arrayBuffer());
      let bin = "";
      for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
      this.onAudio(btoa(bin));
    };
    this.recorder.start();
    this.button.classList.add("on");
  }

  stop() {
    if (this.recorder && this.recorder.state === "recording") this.recorder.stop();
  }
}
