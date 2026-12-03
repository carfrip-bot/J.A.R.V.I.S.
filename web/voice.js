// Riproduzione dell'audio a pezzi (senza stacchi) e riconoscimento vocale del browser.

const GAP = 0.08; // respiro tra due frasi, in secondi

export class Player {
  constructor(onIdle) {
    this.onIdle = onIdle;
    this.ctx = null;
    this.sources = new Set();
    this.nextAt = 0;
    this.generation = 0;
    this.chain = Promise.resolve();
    this.pending = 0;
  }

  // Va chiamato da un gesto dell'utente: i browser bloccano l'audio automatico.
  unlock() {
    if (!this.ctx) {
      this.ctx = new AudioContext();
      this.analyser = this.ctx.createAnalyser();
      this.analyser.fftSize = 512;
      this.analyser.connect(this.ctx.destination);
      this.samples = new Uint8Array(this.analyser.fftSize);
    }
    if (this.ctx.state === "suspended") this.ctx.resume();
  }

  get busy() {
    return this.pending > 0 || this.sources.size > 0;
  }

  get playing() {
    return this.sources.size > 0 && this.ctx.state === "running";
  }

  enqueue(base64, onStart) {
    this.unlock();
    const generation = this.generation;
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    this.pending++;
    // La catena mantiene l'ordine delle frasi anche se la decodifica è asincrona.
    this.chain = this.chain.then(async () => {
      let buffer;
      try {
        buffer = await this.ctx.decodeAudioData(bytes.buffer);
      } catch (error) {
        console.error("Audio non decodificabile", error);
      }
      if (generation !== this.generation) return;
      this.pending--;
      if (!buffer) {
        if (!this.busy) this.onIdle();
        return;
      }
      const source = this.ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(this.analyser);
      const startAt = Math.max(this.ctx.currentTime + 0.02, this.nextAt);
      this.nextAt = startAt + buffer.duration + GAP;
      this.sources.add(source);
      source.onended = () => {
        this.sources.delete(source);
        if (generation === this.generation && !this.busy) this.onIdle();
      };
      source.start(startAt);
      setTimeout(() => generation === this.generation && onStart?.(), (startAt - this.ctx.currentTime) * 1000);
    });
  }

  // Breve segnale di conferma: non passa dall'analizzatore, il reattore resta fermo.
  chime() {
    this.unlock();
    const oscillator = this.ctx.createOscillator();
    const gain = this.ctx.createGain();
    const now = this.ctx.currentTime;
    oscillator.frequency.setValueAtTime(880, now);
    oscillator.frequency.exponentialRampToValueAtTime(1320, now + 0.12);
    gain.gain.setValueAtTime(0.12, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.18);
    oscillator.connect(gain).connect(this.ctx.destination);
    oscillator.start(now);
    oscillator.stop(now + 0.18);
  }

  stop() {
    this.generation++;
    this.pending = 0;
    this.nextAt = 0;
    this.chain = Promise.resolve();
    for (const source of this.sources) source.stop();
    this.sources.clear();
  }

  // Volume istantaneo (0..1) di ciò che si sta ascoltando: guida le pulsazioni del reattore.
  level() {
    if (!this.playing) return 0;
    this.analyser.getByteTimeDomainData(this.samples);
    let sum = 0;
    for (const v of this.samples) sum += ((v - 128) / 128) ** 2;
    return Math.min(1, Math.sqrt(sum / this.samples.length) * 4.2);
  }
}

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;

const ERRORS = {
  "not-allowed": "Microfono non autorizzato: consenti l'accesso dalle impostazioni del sito.",
  "service-not-allowed": "Riconoscimento vocale non consentito da questo browser.",
  "audio-capture": "Nessun microfono rilevato.",
  network: "Il riconoscimento vocale richiede la rete (usa Chrome o Edge).",
  "no-speech": "Nessun comando vocale rilevato.",
};

export class Listener {
  static supported = Boolean(Recognition);

  constructor({ onStart, onPartial, onResult, onError, onEnd }) {
    this.handlers = { onStart, onPartial, onResult, onError, onEnd };
    this.active = null;
  }

  start() {
    if (!Recognition || this.active) return;
    const recognition = new Recognition();
    recognition.lang = "it-IT";
    recognition.interimResults = true;
    recognition.continuous = false;
    const mine = () => this.active === recognition;

    recognition.onstart = () => mine() && this.handlers.onStart();
    recognition.onresult = (event) => {
      if (!mine()) return;
      const results = [...event.results];
      const text = results.map((r) => r[0].transcript).join("").trim();
      if (results.at(-1).isFinal) {
        this.cancel();
        if (text) this.handlers.onResult(text);
        this.handlers.onEnd();
      } else {
        this.handlers.onPartial(text);
      }
    };
    recognition.onerror = (event) => {
      if (mine() && event.error !== "aborted") this.handlers.onError(ERRORS[event.error] || `Errore microfono: ${event.error}`, event.error);
    };
    recognition.onend = () => {
      if (!mine()) return;
      this.active = null;
      this.handlers.onEnd();
    };
    this.active = recognition;
    recognition.start();
  }

  cancel() {
    const recognition = this.active;
    this.active = null;
    recognition?.abort();
  }
}
