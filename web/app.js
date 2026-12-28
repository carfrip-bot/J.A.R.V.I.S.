import { Armor3D } from "./armor3d.js";
import { drawBlueprint } from "./blueprint.js";
import { Reactor } from "./reactor.js";
import { Listener, Player } from "./voice.js";
import { WakeMic } from "./wake.js";

const $ = (selector) => document.querySelector(selector);
const setText = (id, text) => { document.getElementById(id).textContent = text; };

const STATUS = {
  idle: "TUTTI I SISTEMI OPERATIVI",
  listening: "IN ASCOLTO",
  thinking: "ELABORAZIONE IN CORSO",
  speaking: "J.A.R.V.I.S. STA PARLANDO",
  error: "ANOMALIA RILEVATA",
  offline: "SERVER NON RAGGIUNGIBILE",
};

const app = {
  socket: null,
  info: null,
  turn: Date.now() % 1_000_000,
  generating: false,
  state: "idle",
  errors: 0,
  bubble: null,
  voice: true,
  loop: false,
  dictating: false, // la frase detta subito dopo il nome la sta trascrivendo il server
  netHistory: [],
};

const reactor = new Reactor($("#reactor"));
const armor3d = new Armor3D($("#armor3d"));
const player = new Player(() => settle());
let listenPulse = 0;

// ---------------------------------------------------------------- scala del palco
function fit() {
  const scale = Math.min(innerWidth / 1280, innerHeight / 720);
  document.documentElement.style.setProperty("--scale", scale);
  reactor.resize(scale);
  armor3d.resize(scale);
  drawBlueprint($("#blueprint"), scale);
}
addEventListener("resize", fit);
fit();

// Avvio: i pannelli si accendono uno dopo l'altro mentre il reattore si carica.
document.querySelectorAll("#stage .panel, #stage .holo, #composer, nav").forEach((element, i) => {
  element.style.setProperty("--d", `${0.6 + i * 0.05}s`);
});

// ---------------------------------------------------------------- stato
function setState(state, label) {
  app.state = state;
  reactor.state = state === "offline" ? "error" : state;
  setText("status-text", label || STATUS[state]);
  document.body.classList.toggle("listening", state === "listening");
}

function caption(text) {
  const span = document.createElement("span");
  span.textContent = text;
  $("#caption").replaceChildren(span);
}

// Decide cosa fare quando finisce di parlare o di generare.
function settle() {
  if (app.generating || player.busy) {
    if (!player.busy) setState("thinking");
    return;
  }
  if (app.state === "listening" || app.state === "error") return;
  setState("idle");
  if (app.loop) setTimeout(() => app.loop && !app.generating && !player.busy && startListening(), 350);
}

function log(message, bad = false) {
  const item = document.createElement("li");
  item.textContent = message;
  item.classList.toggle("bad", bad);
  const list = $("#ticker");
  list.append(item);
  while (list.children.length > 9) list.firstChild.remove();
}

let toastTimer;
function toast(message) {
  const box = $("#toast");
  box.textContent = message;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, 7000);
}

function reportError(message) {
  setText("errors", ++app.errors);
  log("ERR " + message, true);
  toast(message);
}

// Il reattore pulsa con il volume reale della voce; in ascolto con le parole riconosciute.
reactor.source = () => {
  listenPulse *= 0.93;
  if (player.playing) {
    if (app.state !== "speaking" && app.state !== "listening") setState("speaking");
    return player.level();
  }
  if (app.state === "listening") return 0.1 + listenPulse + 0.05 * Math.sin(performance.now() / 180);
  return 0;
};

const meter = $("#meter");
const armorView = $("#armor-view");
for (let i = 0; i < 28; i++) meter.append(document.createElement("i"));

// Armatura 3D: le linee di richiamo seguono i punti d'aggancio mentre il modello ruota.
const LEADER_ROWS = [66.5, 96, 125.5, 155, 184.5, 214]; // centri delle righe a destra, in px del pannello
const leaders = [...armorView.querySelectorAll(".leaders > g")];
armor3d.onAnchors = (points) => points.forEach(([x, y], i) => {
  const [path, dot] = leaders[i].children;
  const px = (14 + x).toFixed(1);
  const py = (26 + y).toFixed(1);
  path.setAttribute("d", `M${px} ${py}h6L128 ${LEADER_ROWS[i]}h13`);
  dot.setAttribute("cx", px);
  dot.setAttribute("cy", py);
});
armor3d.onLost = () => $("#suit-panel").classList.remove("has-3d");
armor3d.load("/static/armor.bin").then(() => {
  $("#suit-panel").classList.add("has-3d");
  setText("suit-mark", "MARK VII");
}).catch((error) => console.warn("Armatura 3D non disponibile, uso la sagoma vettoriale:", error));
setInterval(() => {
  // il reattore sul petto dell'armatura respira a riposo e pulsa con la voce
  const breath = 0.3 + 0.2 * Math.sin(performance.now() / 700);
  const core = Math.max(reactor.level, breath);
  armorView.style.setProperty("--core", core.toFixed(2));
  armor3d.core = core;
  const head = Math.floor(performance.now() / 45) % 28;
  const live = app.state === "speaking" || app.state === "listening";
  const lit = live ? Math.round(reactor.level * 28) : app.state === "idle" ? 28 : 0;
  [...meter.children].forEach((segment, i) => {
    // in elaborazione scorre un blocco di 7 segmenti
    segment.classList.toggle("on", app.state === "thinking" ? (i - head + 28) % 28 < 7 : i < lit);
  });
}, 60);

// ---------------------------------------------------------------- conversazione
function addMessage(role, text = "") {
  const element = document.createElement("div");
  element.className = `msg ${role}`;
  element.textContent = text;
  const box = $("#messages");
  box.append(element);
  box.scrollTop = box.scrollHeight;
  return element;
}

function send(payload) {
  if (app.socket?.readyState !== WebSocket.OPEN) {
    reportError("Collegamento al server assente.");
    return false;
  }
  app.socket.send(JSON.stringify(payload));
  return true;
}

function silence() {
  wakeMic.capture(null);
  app.dictating = false;
  player.stop();
  listener.cancel();
  app.generating = false;
  app.turn++; // i messaggi in ritardo del turno precedente vengono ignorati
  if (app.bubble && !app.bubble.textContent) app.bubble.remove();
  app.bubble = null;
}

function submit(text) {
  text = text.trim();
  if (!text) return;
  player.unlock();
  silence();
  if (!send({ type: "prompt", turn: app.turn, text, voice: app.voice })) return;
  addMessage("user", text);
  app.bubble = addMessage("assistant");
  app.generating = true;
  caption(text);
  setText("t-token", "--");
  setText("t-voice", "--");
  setState("thinking");
}

function endLoop() {
  app.loop = false;
  $('[data-action="loop"]').setAttribute("aria-pressed", "false");
}

function stopAll() {
  endLoop();
  silence();
  send({ type: "stop" });
  caption("");
  setState("idle", "SISTEMA IN STANDBY");
}

// ---------------------------------------------------------------- voce in ingresso
const listener = new Listener({
  onStart: () => { setState("listening"); caption("Parli pure, Signore…"); },
  onPartial: (text) => { listenPulse = 0.45; caption(text); },
  onResult: (text) => submit(text),
  onError: (message, code) => {
    endLoop(); // dopo un silenzio o un errore la conversazione continua si ferma
    if (code === "no-speech") caption(message);
    else reportError(message);
  },
  onEnd: () => { if (app.state === "listening") setState("idle"); },
});

function startListening() {
  if (!Listener.supported) {
    reportError("Questo browser non supporta il riconoscimento vocale: usa Chrome o Edge.");
    return;
  }
  player.unlock();
  wakeMic.capture(null);
  app.dictating = false;
  if (app.generating || player.busy) {
    silence();
    send({ type: "stop" });
  }
  listener.start();
}

function toggleListening() {
  if (listener.active) {
    listener.cancel();
    setState("idle", "ASCOLTO ANNULLATO");
  } else {
    startListening();
  }
}

// ---------------------------------------------------------------- wake-word
const replying = () => app.generating || player.busy;

const wakeMic = new WakeMic({
  // Resta attiva anche mentre J.A.R.V.I.S. risponde, per poterlo interrompere: la sua voce la toglie dal microfono
  // la cancellazione dell'eco del browser.
  canListen: () => !listener.active && !document.querySelector("dialog[open]"),
  onSegment: (pcm) => {
    if (app.socket?.readyState !== WebSocket.OPEN) return;
    if (replying()) send({ type: "over" }); // lo spezzone che segue è stato sentito sopra la risposta
    app.socket.send(pcm);
  },
  onBlocked: () => caption("Clicchi una volta per attivare la wake-word."),
  onError: (message) => reportError(message),
});

function captureCommand() {
  app.dictating = true;
  setState("listening");
  caption("Parli pure, Signore…");
  wakeMic.capture((pcm) => {
    player.chime();
    if (pcm && send({ type: "dictate" })) {
      app.socket.send(pcm);
      setState("thinking");
    } else startListening();
  });
}

function updateWake(data) {
  const status = data.wake_status;
  const phrase = data.settings.wake_phrases.split(",")[0].trim();
  if (status === "ready") {
    if (!wakeMic.wanted) caption(`Per attivarmi dica «${phrase}».`);
    wakeMic.start();
  } else {
    wakeMic.stop();
  }
  const label = { ready: "IN ATTESA", loading: "CARICA…", error: "ERRORE" }[status];
  setText("mod-stt", label || (Listener.supported ? "PRONTO" : "NON DISP."));
  setText("mod-stt-sub", status === "off" ? "it-IT" : `«${phrase}»`);
  $("#mod-stt").classList.toggle("warn", status === "error" || !Listener.supported);
}

// ---------------------------------------------------------------- messaggi dal server
const ms = (value) => (value >= 1000 ? `${(value / 1000).toFixed(1)} s` : `${value} ms`);

function ttsNote(tts) {
  if (tts.active === "cartesia") return tts.credits != null ? `cloud · ${tts.credits.toLocaleString("it-IT")} crediti` : "cloud";
  const why = { quota: "crediti finiti", auth: "chiave rifiutata", cooldown: "Cartesia non risponde" }[tts.cartesia];
  return why ? `riserva · ${why}` : "locale · cpu";
}

function renderTtsStatus(tts) {
  const box = $("#tts-status");
  box.hidden = tts.cartesia === "off";
  const texts = {
    ready: "Cartesia attiva",
    cooldown: "Cartesia non risponde: uso Supertonic per qualche secondo",
    quota: "Crediti Cartesia esauriti: sto usando Supertonic",
    auth: "Chiave Cartesia non accettata: sto usando Supertonic",
  };
  let text = texts[tts.cartesia] || "";
  if (tts.cartesia === "ready" && tts.credits != null) text += ` · ${tts.credits.toLocaleString("it-IT")} crediti residui`;
  if (tts.cartesia === "quota") {
    text += tts.monitored ? " · torno a Cartesia da sola quando il credito è disponibile" : " · controlla il credito su play.cartesia.ai e poi riattivala";
  }
  setText("tts-status-text", text);
  $("#cartesia-resume").hidden = !["quota", "auth", "cooldown"].includes(tts.cartesia);
}

function renderLlmStatus(llm, s) {
  const names = { groq: "Groq", gemini: "Gemini" };
  const why = { account: "chiave, credito o permessi", busy: "sovraccarico o rete" };
  const wait = (seconds) => (seconds >= 60 ? `${Math.ceil(seconds / 60)} min` : `${Math.max(1, seconds)} s`);
  const parts = [];
  for (const [name, label] of Object.entries(names)) {
    if (!s[`has_${name}_api_key`]) continue;
    const cooling = llm.cooling[name];
    parts.push(cooling ? `${label}: non disponibile (${why[cooling.reason]}), riprovo tra ${wait(cooling.seconds)}` : `${label}: attivo`);
  }
  $("#llm-status").hidden = !parts.length;
  setText("llm-status-text", parts.join(" · "));
  $("#llm-resume").hidden = !Object.keys(llm.cooling).length;
}

const handlers = {
  info(data) {
    app.info = data;
    const s = data.settings;
    setText("version", data.version);
    setText("mod-llm", { groq: "GROQ", gemini: "GEMINI", ollama: "LOCALE" }[data.llm.active]);
    $("#mod-llm").classList.toggle("warn", data.llm.fallback);
    setText("mod-llm-sub", data.llm.fallback ? `${data.model} · riserva` : data.model);
    renderLlmStatus(data.llm, s);
    if (settingsDialog.open) loadAccounts().catch(() => {});
    const engines = { supertonic: "SUPERTONIC", piper: "PIPER", cartesia: "CARTESIA" };
    setText("mod-tts", engines[data.tts.active]);
    setText("mod-tts-sub", ttsNote(data.tts));
    renderTtsStatus(data.tts);
    setText("mod-mem", data.memory_count);
    const ready = data.voice_status !== "loading";
    setText("core-voice", ready ? "100%" : "…");
    setText("core-voice-note", { loading: "CARICAMENTO", ready: "STABILE", fallback: "RIPIEGO" }[data.voice_status]);
    updateWake(data);
  },

  wake(data) {
    if (!wakeMic.canListen() || app.dictating) return;
    log("wake-word");
    if (replying()) { // chiamato mentre risponde: smette di leggere e ascolta
      silence();
      send({ type: "stop" });
    }
    // Da qui la conversazione prosegue senza ripetere la frase; un silenzio la chiude.
    app.loop = true;
    $('[data-action="loop"]').setAttribute("aria-pressed", "true");
    // Si sta già dicendo il comando: il riconoscimento del browser ne perderebbe l'inizio, quindi si finisce di registrarlo qui.
    if (!data.command && wakeMic.speaking) return captureCommand();
    player.chime();
    if (data.command) submit(data.command); // il comando è già arrivato insieme al nome o subito dopo
    else setTimeout(startListening, 220);
  },

  heard(data) {
    if (!app.dictating) return; // nel frattempo si è premuto stop o si è scritto
    app.dictating = false;
    if (data.command) submit(data.command);
    else startListening();
  },

  history({ messages }) {
    $("#messages").replaceChildren();
    app.bubble = null;
    for (const m of messages) addMessage(m.role, m.content);
  },

  first_token(data) {
    setText("t-token", ms(data.ms));
    log("llm " + ms(data.ms));
  },

  delta(data) {
    if (!app.bubble) return;
    app.bubble.textContent += data.text;
    $("#messages").scrollTop = $("#messages").scrollHeight;
    if (!app.voice) caption(app.bubble.textContent.slice(-90));
  },

  sources(data) {
    if (!app.bubble) return;
    const box = document.createElement("div");
    box.className = "sources";
    box.append("Fonti: ");
    data.sources.forEach((source, index) => {
      if (!/^https?:\/\//.test(source.url)) return;
      const link = document.createElement("a");
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = new URL(source.url).hostname.replace(/^www\./, "");
      link.title = source.title;
      box.append(index ? " · " : "", link);
    });
    app.bubble.append(box);
    $("#messages").scrollTop = $("#messages").scrollHeight;
  },

  audio(data) {
    if (data.seq === 0) setText("t-voice", ms(data.since_start_ms));
    setText("t-synth", ms(data.synth_ms));
    setText("t-engine", data.engine.toUpperCase());
    log(`tts ${data.seq} ${ms(data.synth_ms)}`);
    player.enqueue(data.data, () => caption(data.text));
  },

  done() {
    app.generating = false;
    if (app.bubble && !app.bubble.textContent) app.bubble.remove();
    app.bubble = null;
    settle();
  },

  error(data) {
    reportError(data.message);
    addMessage("assistant error", data.message);
    endLoop();
    setState("error");
    setTimeout(() => { if (app.state === "error") { setState("thinking"); settle(); } }, 3500);
  },

  notice(data) {
    toast(data.message);
    log("avviso", true);
    if (/^Account (Google Calendar|Microsoft) /.test(data.message)) {
      loadAccounts().then(() => accountStatus(data.message, data.message.includes("non riuscito"))).catch(() => {});
    }
  },

  telemetry: renderTelemetry,
};

function connect() {
  const socket = new WebSocket(`ws://${location.host}/ws`);
  app.socket = socket;
  socket.onopen = () => {
    setText("link-status", "ONLINE");
    $("#link-status").classList.remove("bad");
    setState("idle");
    log("link attivo");
  };
  socket.onmessage = (event) => {
    const data = JSON.parse(event.data);
    if (data.turn !== undefined && data.turn !== app.turn) return;
    handlers[data.type]?.(data);
  };
  socket.onclose = () => {
    setText("link-status", "OFFLINE");
    $("#link-status").classList.add("bad");
    silence();
    wakeMic.stop();
    setState("offline");
    setTimeout(connect, 2000);
  };
}

// ---------------------------------------------------------------- telemetria
function bar(id, percent, label) {
  const row = document.getElementById(id);
  row.querySelector("u").style.width = `${Math.max(0, Math.min(100, percent))}%`;
  row.querySelector("em").textContent = label ?? `${percent}%`;
}

function renderCpu(cores) {
  const box = $("#cpu-bars");
  while (box.children.length < cores.length) {
    const row = document.createElement("div");
    row.className = "bar";
    row.id = `cpu-${box.children.length}`;
    row.innerHTML = "<span></span><i><u></u></i><em></em>";
    row.firstChild.textContent = `CORE ${box.children.length + 1}`;
    box.append(row);
  }
  cores.forEach((value, i) => bar(`cpu-${i}`, value));
}

function drawNetwork() {
  const canvas = $("#netgraph");
  const ratio = 2;
  canvas.width = 236 * ratio;
  canvas.height = 50 * ratio;
  const g = canvas.getContext("2d");
  g.scale(ratio, ratio);
  g.strokeStyle = "rgba(60,200,255,.15)";
  for (let y = 10; y < 50; y += 13) { g.beginPath(); g.moveTo(0, y); g.lineTo(236, y); g.stroke(); }
  const peak = Math.max(1, ...app.netHistory);
  g.beginPath();
  g.moveTo(0, 50);
  app.netHistory.forEach((v, i) => g.lineTo((i / 59) * 236, 48 - (v / peak) * 44));
  g.lineTo(((app.netHistory.length - 1) / 59) * 236, 50);
  const fill = g.createLinearGradient(0, 0, 0, 50);
  fill.addColorStop(0, "rgba(60,200,255,.6)");
  fill.addColorStop(1, "rgba(60,200,255,.04)");
  g.fillStyle = fill;
  g.fill();
  g.strokeStyle = "#4fbcff";
  g.stroke();
}

function renderTelemetry(t) {
  renderCpu(t.cpu);
  setText("cpu-total", `${t.cpu_total}%`);
  bar("m-ram", t.ram);
  bar("m-swap", t.swap);
  setText("up", `${t.up_mbps.toFixed(2)} Mbps`);
  setText("down", `${t.down_mbps.toFixed(2)} Mbps`);
  app.netHistory.push(t.down_mbps + t.up_mbps);
  if (app.netHistory.length > 60) app.netHistory.shift();
  drawNetwork();

  // Integrità: penalizza solo il carico oltre le soglie di guardia.
  const health = Math.max(0, 100 - Math.max(0, t.cpu_total - 80) - Math.max(0, t.ram - 85) * 2 - Math.max(0, t.disk - 90) * 2);
  setText("health", `${Math.round(health)}%`);

  setText("power", t.battery ? `${t.battery.percent}%` : "100%");
  setText("power-note", !t.battery || t.battery.plugged ? "RETE ELETTRICA" : "A BATTERIA");

  const two = (n) => String(Math.floor(n)).padStart(2, "0");
  setText("uptime", `${two(t.uptime / 86400)}:${two((t.uptime / 3600) % 24)}:${two((t.uptime / 60) % 60)}:${two(t.uptime % 60)}`);
  setText("processes", t.processes);

  // Armatura: ogni zona corrisponde a una risorsa e diventa ambra o rossa quando è sotto sforzo.
  const zones = [
    ["head", "s-cpu", `${100 - t.cpu_total}%`, t.cpu_total, 75, 92],
    ["chest", "s-reactor", `${Math.round(health)}%`, 100 - health, 20, 40],
    ["torso", "s-ram", `${100 - t.ram}%`, t.ram, 85, 94],
    ["arms", "s-gpu", t.gpu ? `${t.gpu.load}%` : "N/D", t.gpu?.load ?? 0, 85, 97],
    ["hands", "s-temp", t.gpu ? `${t.gpu.temp}°C` : "N/D", t.gpu?.temp ?? 0, 78, 88],
    ["legs", "s-disk", `${100 - t.disk}%`, t.disk, 90, 97],
  ];
  let worst = 0;
  for (const [zone, id, text, value, warn, crit] of zones) {
    const level = value >= crit ? 2 : value >= warn ? 1 : 0;
    worst = Math.max(worst, level);
    setText(id, text);
    document.getElementById(id).className = ["", "warn", "crit"][level];
    armor3d.setLevel(zone, level);
    if (level) armorView.style.setProperty(`--c-${zone}`, level === 2 ? "var(--danger)" : "var(--warn)");
    else armorView.style.removeProperty(`--c-${zone}`);
  }
  setText("suit-foot", ["TUTTI I SISTEMI OPERATIVI", "CARICO ELEVATO", "ATTENZIONE: SOVRACCARICO"][worst]);

  const w = t.weather;
  setText("env-place", w ? w.place.toUpperCase() : "");
  bar("e-temp", w ? (w.temp + 10) * 2 : 0, w ? `${Math.round(w.temp)}°C` : "--");
  bar("e-hum", w ? w.humidity : 0, w ? `${w.humidity}%` : "--");
  bar("e-press", w ? w.pressure - 960 : 0, w ? `${w.pressure} hPa` : "--");
  $("#env-setup").hidden = Boolean(app.info?.settings.city);
}

function clock() {
  const now = new Date();
  setText("date", now.toLocaleDateString("it-IT", { day: "2-digit", month: "2-digit", year: "numeric" }));
  setText("time", now.toLocaleTimeString("it-IT"));
}
setInterval(clock, 500);
clock();

let globePhase = 0;
const meridians = $("#meridians");
for (let i = 0; i < 5; i++) {
  const ellipse = document.createElementNS("http://www.w3.org/2000/svg", "ellipse");
  ellipse.setAttribute("cx", 41);
  ellipse.setAttribute("cy", 41);
  ellipse.setAttribute("ry", 34);
  meridians.append(ellipse);
}
setInterval(() => {
  globePhase += 0.04;
  [...meridians.children].forEach((e, i) => e.setAttribute("rx", Math.abs(34 * Math.cos(globePhase + (i * Math.PI) / 5)).toFixed(1)));
}, 80);

// ---------------------------------------------------------------- impostazioni
const settingsDialog = $("#settings-dialog");
const form = $("#settings-form");
let remote = null;

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

// Ogni modello della catena ha la propria impostazione: cambiare motore o ripiegare non tocca le altre.
const PROVIDERS = ["groq", "gemini", "ollama"];

function showModelFields() {
  const shown = PROVIDERS.slice(PROVIDERS.indexOf(form.provider.value));
  for (const name of PROVIDERS) form[`model_${name}`].closest("label").hidden = !shown.includes(name);
}

function fillModels() {
  for (const name of PROVIDERS) {
    $(`#models-${name}`).replaceChildren(...remote.models[name].map((m) => new Option(m, m)));
    form[`model_${name}`].value = remote.settings[`${name}_model`];
  }
  showModelFields();
}

// Ogni motore ha la propria voce, salvata a parte: cambiare motore o ripiegare non tocca le altre.
const VOICE_ENGINES = ["cartesia", "supertonic", "piper"];
const voiceEngines = () => (form.tts_engine.value === "auto" ? ["cartesia", "supertonic"] : [form.tts_engine.value]);

function showVoiceFields() {
  const shown = voiceEngines();
  for (const name of VOICE_ENGINES) form[`voice_${name}`].closest("label").hidden = !shown.includes(name);
}

async function fillVoices(engine) {
  const select = form[`voice_${engine}`];
  select.replaceChildren(new Option("Caricamento…", ""));
  const { voices, error } = await api(`/api/voices?engine=${engine}`);
  select.replaceChildren(...voices.map((v) => new Option(v.name, v.id)));
  if (!voices.length) select.replaceChildren(new Option(engine === "cartesia" ? "Salva prima la chiave API" : "Nessuna voce", ""));
  const saved = remote.settings[`${engine}_voice`];
  // Una voce salvata che l'elenco non contiene (rete assente, elenco troncato) resta selezionata: salvando non si perde.
  if (saved && voices.length && !voices.some((v) => v.id === saved)) select.prepend(new Option("Voce salvata", saved));
  if (saved && select.querySelector(`option[value="${CSS.escape(saved)}"]`)) select.value = saved;
  return error;
}

async function fillAllVoices() {
  showVoiceFields();
  const errors = await Promise.all(voiceEngines().map(fillVoices));
  setText("settings-error", errors.filter(Boolean).join(" "));
}

function fillSecrets() {
  for (const tag of form.querySelectorAll("[data-has]")) {
    tag.textContent = remote.settings[`has_${tag.dataset.has}`] ? "✓ configurata" : "";
  }
}

async function openSettings() {
  try {
    remote = await api("/api/settings");
  } catch (error) {
    reportError(`Impostazioni non disponibili: ${error.message}`);
    return;
  }
  const s = remote.settings;
  form.reset();
  for (const name of ["provider", "tts_engine", "speed", "quality", "city", "wake_phrases", "agenda_ai"]) form[name].value = s[name];
  form.wake_enabled.checked = s.wake_enabled;
  form.agenda_enabled.checked = s.agenda_enabled;
  form.web_search_enabled.checked = s.web_search_enabled;
  form.mail_vip.value = s.mail_vip;
  form.home_enabled.checked = s.home_enabled;
  for (const name of ["home_url", "home_sensitive", "home_exclude", "home_routines"]) form[name].value = s[name];
  setText("home-status", "");
  setText("account-status", "");
  loadAccounts().catch((e) => setText("account-status", `Account non disponibili: ${e.message}`));
  form.speed_out.value = `${Number(s.speed).toFixed(2)}×`;
  setText("settings-error", s.provider === "ollama" && !remote.ollama_online ? "Ollama non risponde: avvialo oppure passa a Groq o Gemini." : "");
  for (const name of VOICE_ENGINES) form[`voice_${name}`].replaceChildren();
  fillModels();
  fillSecrets();
  if (app.info?.tts) renderTtsStatus(app.info.tts);
  if (app.info?.llm) renderLlmStatus(app.info.llm, s);
  if (!settingsDialog.open) settingsDialog.showModal();
  await fillAllVoices();
}

async function saveSettings() {
  const patch = {
    provider: form.provider.value,
    tts_engine: form.tts_engine.value,
    speed: Number(form.speed.value),
    quality: Number(form.quality.value),
    city: form.city.value,
    wake_enabled: form.wake_enabled.checked,
    wake_phrases: form.wake_phrases.value,
    agenda_enabled: form.agenda_enabled.checked,
    web_search_enabled: form.web_search_enabled.checked,
    agenda_ai: form.agenda_ai.value,
    mail_vip: form.mail_vip.value,
    home_enabled: form.home_enabled.checked,
    home_url: form.home_url.value,
    home_sensitive: form.home_sensitive.value,
    home_exclude: form.home_exclude.value,
    home_routines: form.home_routines.value,
  };
  for (const name of VOICE_ENGINES) {
    if (form[`voice_${name}`].value) patch[`${name}_voice`] = form[`voice_${name}`].value;
  }
  for (const name of PROVIDERS) {
    if (form[`model_${name}`].value.trim()) patch[`${name}_model`] = form[`model_${name}`].value.trim();
  }
  for (const name of ["groq_api_key", "gemini_api_key", "cartesia_api_key", "cartesia_admin_key", "tavily_api_key", "home_token"]) {
    if (form[name].value.trim()) patch[name] = form[name].value.trim();
    form[name].value = "";
  }
  const saved = await api("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  remote.settings = saved.settings;
  fillSecrets();
}

// ---------------- account di posta e calendario (salvati subito, non con «Salva»)
const KIND_NAMES = { imap: "Posta IMAP", ics: "Calendario iCal", caldav: "Calendario CalDAV", google: "Google OAuth (Gmail e Calendar)", microsoft: "Microsoft (posta e calendario)" };
const PRESETS = {
  imap: {
    gmail: { label: "Gmail", host: "imap.gmail.com", help: "Gmail: serve una «password per le app» (Account Google → Sicurezza → Verifica in due passaggi → Password per le app). La password normale non funziona." },
    icloud: { label: "iCloud", host: "imap.mail.me.com", help: "iCloud: utente = il tuo ID Apple, password = password specifica per le app (account.apple.com)." },
    fastmail: { label: "Fastmail", host: "imap.fastmail.com", help: "Fastmail: password specifica per le app (Impostazioni → Privacy e sicurezza)." },
    yahoo: { label: "Yahoo", host: "imap.mail.yahoo.com", help: "Yahoo: password per le app (Sicurezza account)." },
    aruba: { label: "Aruba", host: "imaps.aruba.it", help: "Aruba: utente = indirizzo completo, password della casella." },
    zoho: { label: "Zoho", host: "imap.zoho.com", help: "Zoho: con la verifica in due passaggi serve una password specifica per le app." },
  },
  caldav: {
    icloud: { label: "iCloud", url: "https://caldav.icloud.com", help: "iCloud: utente = il tuo ID Apple, password = password specifica per le app." },
    fastmail: { label: "Fastmail", url: "https://caldav.fastmail.com/dav/", help: "Fastmail: password specifica per le app con accesso a CalDAV." },
  },
};
const KIND_HELP = {
  imap: "Sola lettura: JARVIS non scrive, non cancella e non segna le mail come lette. Outlook/Hotmail non accettano più la password: per loro scegli «Microsoft».",
  ics: "Google Calendar: impostazioni del calendario → «Indirizzo segreto in formato iCal». Outlook.com: Calendario → Condividi → Pubblica → link ICS (si aggiorna con ritardo). Chi ha l'indirizzo vede il calendario.",
  caldav: "Per Google usa invece l'indirizzo iCal: CalDAV con password non è più accettato.",
  google: "Seleziona il file JSON OAuth di tipo App desktop. Attiva Gmail API e Google Calendar API e autorizza gli ambiti gmail.readonly, gmail.send e quelli Calendar. JARVIS conserva client secret e token cifrati. Dopo aver aggiunto gli ambiti, premi «Ricollega» per concederli.",
  microsoft: "Serve un'app gratuita su entra.microsoft.com → Registrazioni app → Nuova (account in qualsiasi directory e personali; Autenticazione: «Consenti flussi per client pubblici» = Sì; Autorizzazioni API delegate: Mail.Read, Calendars.ReadWrite). Copia qui l'ID applicazione, salva e premi «Collega».",
};
const accountDialog = $("#account-dialog");
const accountForm = $("#account-form");
let accounts = [];

async function loadAccounts() {
  accounts = (await api("/api/accounts")).accounts;
  renderAccounts();
}

function accountStatus(content, bad = false) {
  const box = $("#account-status");
  box.className = bad ? "tiny bad" : "tiny";
  box.replaceChildren(content);
}

function actionButton(text, handler, className = "") {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = text;
  button.className = className;
  button.addEventListener("click", () => handler().catch((e) => accountStatus(`Operazione fallita: ${e.message}`, true)));
  return button;
}

function renderAccounts() {
  $("#account-list").replaceChildren(...accounts.map((account) => {
    const row = document.createElement("li");
    const name = Object.assign(document.createElement("span"), { className: "acc-name", textContent: account.label });
    const needsLink = ["microsoft", "google"].includes(account.kind) && !account.has_refresh_token;
    const kind = Object.assign(document.createElement("small"), { textContent: KIND_NAMES[account.kind] + (needsLink ? " · da collegare" : "") });
    row.append(name, kind);
    if (account.kind === "microsoft") row.append(actionButton(needsLink ? "Collega" : "Ricollega", () => connectMicrosoft(account)));
    if (account.kind === "google") row.append(actionButton(needsLink ? "Collega" : "Ricollega", () => connectGoogle(account)));
    row.append(
      actionButton("Prova", () => testAccount(account)),
      actionButton("Modifica", async () => openAccountDialog(account)),
      actionButton("Rimuovi", () => removeAccount(account), "danger"),
    );
    return row;
  }));
}

async function accountCall(path, method) {
  const response = await fetch(path, { method });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function testAccount(account) {
  accountStatus(`Provo «${account.label}»…`);
  const result = await accountCall(`/api/accounts/${account.id}/test`, "POST");
  accountStatus(`${account.label}: ${result.message}`, !result.ok);
}

async function removeAccount(account) {
  if (!confirm(`Rimuovere l'account «${account.label}»?`)) return;
  accounts = (await accountCall(`/api/accounts/${account.id}`, "DELETE")).accounts;
  renderAccounts();
  accountStatus(`Account «${account.label}» rimosso.`);
}

async function connectMicrosoft(account) {
  const result = await accountCall(`/api/accounts/${account.id}/microsoft/connect`, "POST");
  if (!result.ok) return accountStatus(result.message, true);
  const link = Object.assign(document.createElement("a"), { href: result.verification_uri, target: "_blank", rel: "noopener", textContent: result.verification_uri });
  const box = document.createElement("span");
  box.append("Apri ", link, ` e inserisci il codice ${result.user_code} (valido ${Math.round(result.expires_in / 60)} minuti). Poi accedi con l'account Microsoft e accetta.`);
  accountStatus(box);
}

async function connectGoogle(account) {
  accountStatus("Apro l'autorizzazione Google nel browser…");
  const result = await accountCall(`/api/accounts/${account.id}/google/connect`, "POST");
  if (!result.ok) return accountStatus(result.message, true);
  accountStatus("Completa l'autorizzazione nella finestra del browser. Al termine JARVIS ti avviserà qui.");
}

function showAccountKind() {
  const kind = accountForm.kind.value;
  for (const field of accountForm.querySelectorAll("[data-kind]")) field.hidden = !field.dataset.kind.split(" ").includes(kind);
  const presets = PRESETS[kind] || {};
  accountForm.preset.replaceChildren(new Option("Altro (manuale)", ""), ...Object.entries(presets).map(([id, p]) => new Option(p.label, id)));
  setText("account-help", KIND_HELP[kind]);
}

function applyPreset() {
  const preset = (PRESETS[accountForm.kind.value] || {})[accountForm.preset.value];
  if (!preset) return setText("account-help", KIND_HELP[accountForm.kind.value]);
  if (preset.host) accountForm.host.value = preset.host;
  if (preset.url) accountForm.caldav_url.value = preset.url;
  if (!accountForm.label.value.trim()) accountForm.label.value = preset.label;
  setText("account-help", preset.help);
}

function openAccountDialog(account = null) {
  accountForm.reset();
  accountForm.dataset.id = account?.id || "";
  accountForm.kind.disabled = Boolean(account);  // il tipo di un account non cambia: se ne crea un altro
  accountForm.kind.value = account?.kind || "imap";
  accountForm.google_client_json.value = "";
  showAccountKind();
  setText("account-error", "");
  for (const tag of accountForm.querySelectorAll("[data-has]")) tag.textContent = account?.[`has_${tag.dataset.has}`] ? "✓ salvata" : "";
  if (account) {
    accountForm.label.value = account.label;
    accountForm.host.value = account.host || "";
    accountForm.port.value = account.port || 993;
    accountForm.username.value = account.username || "";
    accountForm.caldav_url.value = account.url || "";
    accountForm.client_id.value = account.client_id || "";
    accountForm.tenant.value = account.tenant || "common";
  }
  accountDialog.showModal();
}

async function saveAccount() {
  const kind = accountForm.kind.value;
  const payload = { id: accountForm.dataset.id || undefined, kind, label: accountForm.label.value };
  if (kind === "imap") Object.assign(payload, { host: accountForm.host.value, port: accountForm.port.value, username: accountForm.username.value, password: accountForm.password.value, ssl: true });
  if (kind === "ics") payload.url = accountForm.ics_url.value;
  if (kind === "caldav") Object.assign(payload, { url: accountForm.caldav_url.value, username: accountForm.username.value, password: accountForm.password.value });
  if (kind === "microsoft") Object.assign(payload, { client_id: accountForm.client_id.value, tenant: accountForm.tenant.value });
  if (kind === "google" && accountForm.google_client_json.files[0]) {
    try { payload.client_config = JSON.parse(await accountForm.google_client_json.files[0].text()); }
    catch { return setText("account-error", "Il file selezionato non è un JSON OAuth valido."); }
  }
  const response = await fetch("/api/accounts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) return setText("account-error", result.error || `Errore HTTP ${response.status}`);
  accounts = result.accounts;
  renderAccounts();
  accountDialog.close();
  const saved = accounts.find((a) => a.id === result.id);
  accountStatus(["microsoft", "google"].includes(saved?.kind) && !saved.has_refresh_token ? "Account salvato: ora premi «Collega»." : "Account salvato: premi «Prova» per verificarlo.");
}

$("#account-add").addEventListener("click", () => openAccountDialog());
accountForm.kind.addEventListener("change", showAccountKind);
accountForm.preset.addEventListener("change", applyPreset);
accountForm.addEventListener("submit", (event) => {
  if (event.submitter?.value !== "save") return;
  event.preventDefault();  // il dialogo resta aperto se i dati non sono validi
  saveAccount().catch((e) => setText("account-error", `Salvataggio fallito: ${e.message}`));
});

form.provider.addEventListener("change", showModelFields);
$("#llm-resume").addEventListener("click", () => {
  api("/api/llm/resume", { method: "POST" }).catch((e) => reportError(`Riprova fallita: ${e.message}`));
});
form.tts_engine.addEventListener("change", () => fillAllVoices().catch((e) => setText("settings-error", e.message)));
$("#cartesia-resume").addEventListener("click", () => {
  api("/api/tts/cartesia/resume", { method: "POST" }).catch((e) => reportError(`Riattivazione fallita: ${e.message}`));
});
form.speed.addEventListener("input", () => { form.speed_out.value = `${Number(form.speed.value).toFixed(2)}×`; });
form.addEventListener("submit", (event) => {
  if (event.submitter?.value === "save") saveSettings().catch((e) => reportError(`Salvataggio fallito: ${e.message}`));
});
$("#home-test").addEventListener("click", async () => {
  const box = $("#home-status");
  box.className = "tiny";
  setText("home-status", "Provo…");
  try {
    await saveSettings();
    const result = await accountCall("/api/home/test", "POST");
    box.className = result.ok ? "tiny" : "tiny bad";
    setText("home-status", result.message);
  } catch (error) {
    box.className = "tiny bad";
    setText("home-status", `Prova fallita: ${error.message}`);
  }
});
$("#test-voice").addEventListener("click", async () => {
  player.unlock();
  try {
    await saveSettings();
    if (voiceEngines().includes("cartesia") && !form.voice_cartesia.value) await fillAllVoices();
    silence();
    app.generating = send({ type: "say", turn: app.turn, text: "Buonasera, Signore. Tutti i sistemi sono operativi. Come posso aiutarla?" });
    if (app.generating) setState("thinking");
  } catch (error) {
    setText("settings-error", `Prova fallita: ${error.message}`);
  }
});

// ---------------------------------------------------------------- memoria
const memoryDialog = $("#memory-dialog");

async function openMemory() {
  const { entries } = await api("/api/memory");
  const items = entries.map((entry) => {
    const li = document.createElement("li");
    const time = document.createElement("time");
    time.textContent = entry.timestamp || "";
    li.append(time, entry.text || "");
    return li;
  });
  if (!items.length) items.push(Object.assign(document.createElement("li"), { textContent: "Nessun ricordo salvato." }));
  $("#memory-list").replaceChildren(...items);
  if (!memoryDialog.open) memoryDialog.showModal();
}

$("#memory-close").addEventListener("click", () => memoryDialog.close());
$("#memory-wipe").addEventListener("click", async () => {
  if (!confirm("Cancellare definitivamente tutta la memoria persistente su disco?")) return;
  await api("/api/memory", { method: "DELETE" });
  await openMemory();
});

// ---------------------------------------------------------------- comandi
function toggleLog(force) {
  const panel = $("#log");
  panel.hidden = force === undefined ? !panel.hidden : !force;
  $('[data-action="log"]').setAttribute("aria-pressed", String(!panel.hidden));
  $("#messages").scrollTop = $("#messages").scrollHeight;
}

const actions = {
  mic: toggleListening,
  stop: stopAll,
  log: () => toggleLog(),
  loop(button) {
    app.loop = !app.loop;
    button.setAttribute("aria-pressed", String(app.loop));
    if (app.loop && !app.generating && !player.busy) startListening();
  },
  voice(button) {
    app.voice = !app.voice;
    button.setAttribute("aria-pressed", String(app.voice));
    if (!app.voice) player.stop();
    settle();
  },
  memory: () => openMemory().catch((e) => reportError(`Memoria non disponibile: ${e.message}`)),
  settings: openSettings,
  reset() {
    stopAll();
    send({ type: "reset" });
    setState("idle", "LOG AZZERATO");
  },
  fullscreen() {
    if (document.fullscreenElement) document.exitFullscreen();
    else document.documentElement.requestFullscreen();
  },
};

$("nav").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  player.unlock();
  actions[button.dataset.action](button);
  button.blur(); // così Spazio torna a controllare il microfono
});
$("#mic-btn").addEventListener("click", (event) => { toggleListening(); event.currentTarget.blur(); });
$("[data-close-log]").addEventListener("click", () => toggleLog(false));
$("#env-setup").addEventListener("click", () => openSettings().then(() => form.city.focus()));
$("#composer").addEventListener("submit", (event) => {
  event.preventDefault();
  submit($("#prompt").value);
  $("#prompt").value = "";
});
addEventListener("keydown", (event) => {
  if (document.querySelector("dialog[open]")) return;
  if (event.key === "Escape") stopAll();
  else if (event.code === "Space" && !event.repeat && !event.target.closest("input, button, select")) {
    event.preventDefault();
    toggleListening();
  }
});
addEventListener("pointerdown", () => player.unlock(), { once: true });

setText("mod-stt", Listener.supported ? "PRONTO" : "NON DISP.");
$("#mod-stt").classList.toggle("warn", !Listener.supported);
connect();
