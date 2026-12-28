// Microfono in attesa della wake-word: individua gli spezzoni di parlato in base al volume
// e passa al server solo quelli (PCM 16 bit, 16 kHz). Il silenzio non esce dalla pagina.

const RATE = 16000;
const FRAME_MS = 32;
const PRE_ROLL = 10; // frame conservati prima dell'inizio, per non tagliare la prima sillaba
const START_FRAMES = 3;
const END_FRAMES = 18; // circa 0,6 s di silenzio chiudono la frase
const MIN_VOICED = 10;
const MAX_FRAMES = Math.floor(8000 / FRAME_MS);
const COOLDOWN_MS = 500; // coda della voce dell'assistente dopo che ha finito

export class Segmenter {
  constructor(onSegment) {
    this.onSegment = onSegment;
    this.floor = 0.004;
    this.capture = null; // se impostata, riceve la prossima frase al posto di onSegment (null se era solo rumore)
    this.reset();
  }

  reset() {
    this.frames = [];
    this.speaking = false;
    this.loud = 0;
    this.quiet = 0;
    this.voiced = 0;
  }

  push(frame) {
    let sum = 0;
    for (const v of frame) sum += v * v;
    const rms = Math.sqrt(sum / frame.length);
    const isLoud = rms > Math.max(0.012, this.floor * 3);
    this.frames.push(frame);

    if (!this.speaking) {
      this.floor = 0.95 * this.floor + 0.05 * Math.min(rms, 0.1);
      this.loud = isLoud ? this.loud + 1 : 0;
      if (this.frames.length > PRE_ROLL) this.frames.shift();
      if (this.loud >= START_FRAMES) {
        this.speaking = true;
        this.voiced = this.loud;
      }
      return;
    }

    this.quiet = isLoud ? 0 : this.quiet + 1;
    if (isLoud) this.voiced++;
    const tooLong = this.frames.length >= MAX_FRAMES;
    if (this.quiet >= END_FRAMES || tooLong) {
      if (tooLong) this.floor = rms; // rumore continuo: alza la soglia
      const pcm = this.voiced >= MIN_VOICED ? toPcm(this.frames) : null;
      const capture = this.capture;
      this.capture = null;
      this.reset();
      if (capture) capture(pcm);
      else if (pcm) this.onSegment(pcm);
    }
  }
}

function toPcm(frames) {
  const pcm = new Int16Array(frames.length * frames[0].length);
  let offset = 0;
  for (const frame of frames) {
    for (const v of frame) pcm[offset++] = Math.max(-1, Math.min(1, v)) * 32767;
  }
  return pcm.buffer;
}

export class WakeMic {
  constructor({ canListen, onSegment, onBlocked, onError }) {
    this.canListen = canListen;
    this.onBlocked = onBlocked;
    this.onError = onError;
    this.segmenter = new Segmenter(onSegment);
    this.wanted = false;
    this.session = null;
    this.resumeAt = 0;
    const resume = () => this.session?.ctx.resume();
    addEventListener("pointerdown", resume);
    addEventListener("keydown", resume);
  }

  async start() {
    if (this.wanted) return;
    this.wanted = true;
    let stream, ctx;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      ctx = new AudioContext({ sampleRate: RATE });
      await ctx.audioWorklet.addModule("/static/wake-worklet.js");
    } catch (error) {
      stream?.getTracks().forEach((t) => t.stop());
      ctx?.close();
      this.onError(`Wake-word non disponibile: microfono inaccessibile (${error.name}).`);
      return; // "wanted" resta vero: niente richieste ripetute a ogni aggiornamento
    }
    // Disattivata (o già riavviata) mentre si aspettava il permesso.
    if (!this.wanted || this.session) {
      stream.getTracks().forEach((t) => t.stop());
      ctx.close();
      return;
    }
    const node = new AudioWorkletNode(ctx, "frames");
    node.port.onmessage = ({ data }) => {
      if (!this.canListen()) {
        this.segmenter.reset();
        this.resumeAt = performance.now() + COOLDOWN_MS;
      } else if (performance.now() >= this.resumeAt) {
        this.segmenter.push(data);
      }
    };
    ctx.createMediaStreamSource(stream).connect(node);
    node.connect(ctx.destination); // il nodo non scrive nulla in uscita: serve solo a tenerlo attivo
    this.session = { stream, ctx };
    if (ctx.state === "suspended") this.onBlocked();
  }

  get speaking() {
    return this.segmenter.speaking;
  }

  // La frase in corso va a "callback"; con null si rinuncia.
  capture(callback) {
    this.segmenter.capture = callback;
  }

  stop() {
    this.wanted = false;
    this.capture(null);
    this.session?.stream.getTracks().forEach((t) => t.stop());
    this.session?.ctx.close();
    this.session = null;
    this.segmenter.reset();
  }
}
