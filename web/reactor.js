// Reattore ARC 4.0. Gli strati fissi si disegnano una sola volta e poi si ruotano; a ogni fotogramma si
// disegnano solo le parti vive (banda segmentata, accenti ambra, onde, scansione), così il costo resta basso
// anche su grafica integrata.

const SIZE = 480;
const FRAME_MIN_MS = 12; // 60 Hz passano tutti, 120/144 Hz ne disegnano uno su due
const C = SIZE / 2;
const TAU = Math.PI * 2;
const DEG = Math.PI / 180;

const TINT = { idle: "92,214,255", speaking: "92,214,255", thinking: "110,170,255", listening: "69,240,181", error: "255,93,108" };
const BAND = { idle: "125,205,245", speaking: "150,222,255", thinking: "125,180,255", listening: "95,240,190", error: "255,110,120" };
const SPEED = { idle: 1, listening: 1.6, thinking: 3.4, speaking: 1.8, error: 0.35 };
// Arco acceso della banda per stato: in elaborazione si stringe e gira come un indicatore di attesa.
const SPAN = { idle: 215 * DEG, listening: 250 * DEG, thinking: 75 * DEG, speaking: 220 * DEG, error: 140 * DEG };
const SWEEP = { idle: 0.1, listening: 0.2, thinking: 0.38, speaking: 0.16, error: 0.12 };

const BAND_IN = 154;
const BAND_OUT = 182;
const BAND_SEGMENTS = 72;
const FONT = 'Bahnschrift, "DIN Alternate", "Roboto Condensed", "Segoe UI", sans-serif';

const clamp = (x) => Math.max(0, Math.min(1, x));
const ease = (x) => 1 - (1 - clamp(x)) ** 3;
const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a)); return t * t * (3 - 2 * t); };

function layer(scale, draw) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = Math.round(SIZE * scale);
  const g = canvas.getContext("2d");
  g.scale(scale, scale);
  g.translate(C, C);
  draw(g);
  return canvas;
}

function arc(g, radius, from, to, width, color, glow = 0, glowColor = "#3cc8ff") {
  g.beginPath();
  g.arc(0, 0, radius, from, to);
  g.lineWidth = width;
  g.strokeStyle = color;
  g.shadowBlur = glow;
  g.shadowColor = glowColor;
  g.stroke();
  g.shadowBlur = 0;
}

function radial(g, angle, r1, r2, width, color) {
  g.beginPath();
  g.moveTo(Math.cos(angle) * r1, Math.sin(angle) * r1);
  g.lineTo(Math.cos(angle) * r2, Math.sin(angle) * r2);
  g.lineWidth = width;
  g.strokeStyle = color;
  g.stroke();
}

function sector(g, inner, outer, from, to) {
  g.beginPath();
  g.arc(0, 0, outer, from, to);
  g.arc(0, 0, inner, to, from, true);
  g.closePath();
}

// ------------------------------------------------------------------ strati fissi
// Cornice esterna: archi spezzati, staffe e morsetti, come nel riferimento.
function drawFrame(g) {
  for (const [a, b] of [[-84, -12], [4, 58], [72, 152], [166, 248], [258, 270]]) {
    arc(g, 219, a * DEG, b * DEG, 1, "rgba(120,210,255,.45)");
  }
  for (const [a, b] of [[-38, 8], [96, 128], [198, 232]]) {
    arc(g, 226, a * DEG, b * DEG, 3, "#5cd6ff", 8);
    radial(g, a * DEG, 219, 231, 1.5, "#5cd6ff");
    radial(g, b * DEG, 219, 231, 1.5, "#5cd6ff");
  }
  for (const a of [20, 31, 140, 300]) {
    g.save();
    g.rotate(a * DEG);
    g.lineWidth = 1;
    g.strokeStyle = "rgba(150,225,255,.75)";
    g.strokeRect(213, -5, 15, 10);
    g.fillStyle = "rgba(92,214,255,.28)";
    g.fillRect(215, -3, 11, 6);
    g.restore();
  }
  g.fillStyle = "#bfeaff";
  for (const a of [-90, 0, 90, 180]) {
    g.beginPath();
    g.arc(Math.cos(a * DEG) * 212, Math.sin(a * DEG) * 212, 2.2, 0, TAU);
    g.fill();
  }
}

// Corona di tacche fitte.
function drawTicks(g) {
  arc(g, 206, 0, TAU, 1, "rgba(92,214,255,.5)");
  for (let i = 0; i < 240; i++) {
    const major = i % 10 === 0;
    const mid = i % 5 === 0;
    radial(
      g, (i / 240) * TAU, 204, 204 - (major ? 13 : mid ? 8 : 5), major ? 1.6 : 1,
      major ? "rgba(200,240,255,.95)" : mid ? "rgba(92,214,255,.7)" : "rgba(92,214,255,.38)",
    );
  }
  arc(g, 188, 0, TAU, 0.8, "rgba(92,214,255,.25)");
}

// Anelli interni sottili: girano al contrario della corona.
function drawRings(g) {
  arc(g, 150, 0, TAU, 1.4, "rgba(170,230,255,.85)", 10);
  const step = TAU / 90;
  for (let i = 0; i < 90; i++) arc(g, 143, i * step, i * step + step * 0.45, 4, "rgba(92,214,255,.32)");
  for (const [a, b] of [[10, 100], [130, 215], [240, 330]]) arc(g, 135, a * DEG, b * DEG, 1.6, "rgba(92,214,255,.75)", 4);
  arc(g, 130, 0, TAU, 0.8, "rgba(92,214,255,.4)");
}

// Disco centrale scuro con la meccanica incisa, appena visibile sotto la scritta.
function drawDisc(g) {
  const fill = g.createRadialGradient(0, 0, 10, 0, 0, 127);
  fill.addColorStop(0, "rgba(6,32,50,.97)");
  fill.addColorStop(1, "rgba(2,12,22,.97)");
  g.beginPath();
  g.arc(0, 0, 127, 0, TAU);
  g.fillStyle = fill;
  g.fill();

  const ink = "rgba(110,200,245,.17)";
  g.lineWidth = 1;
  g.strokeStyle = ink;
  g.beginPath();
  const tooth = TAU / 48;
  for (let i = 0; i < 48; i++) {
    g.arc(0, 0, 117, i * tooth, i * tooth + tooth * 0.5);
    g.arc(0, 0, 111, i * tooth + tooth * 0.5, (i + 1) * tooth);
  }
  g.closePath();
  g.stroke();
  for (const r of [101, 85, 58, 30]) arc(g, r, 0, TAU, 1, ink);
  for (let i = 0; i < 12; i++) radial(g, (i / 12) * TAU, 58, 85, 1, ink);
  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * TAU + 0.2;
    g.beginPath();
    g.arc(Math.cos(a) * 93, Math.sin(a) * 93, 3, 0, TAU);
    g.strokeStyle = ink;
    g.stroke();
  }
  g.beginPath();
  for (let i = 0; i <= 6; i++) g.lineTo(Math.cos((i * TAU) / 6) * 44, Math.sin((i * TAU) / 6) * 44);
  g.stroke();
  arc(g, 127, 0, TAU, 1.5, "rgba(120,215,255,.75)", 8);
}

function drawTitle(g) {
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.font = `600 31px ${FONT}`;
  g.letterSpacing = "4px";
  g.fillStyle = "#e6f8ff";
  g.shadowColor = "#5cd6ff";
  for (const blur of [22, 8]) {
    g.shadowBlur = blur;
    g.fillText("J.A.R.V.I.S.", 2, -2);
  }
  g.shadowBlur = 0;
  g.fillStyle = "rgba(92,214,255,.65)";
  g.fillRect(-100, 24, 52, 1);
  g.fillRect(48, 24, 52, 1);
  g.font = `600 8.5px ${FONT}`;
  g.letterSpacing = "3px";
  g.fillStyle = "rgba(150,220,250,.85)";
  g.fillText("SISTEMA 4.0", 1.5, 25);
}

// ------------------------------------------------------------------ reattore
export class Reactor {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.state = "idle";
    this.level = 0;
    this.source = () => 0;
    this.angles = { frame: 0, ticks: 0, rings: 0, disc: 0, band: -200 * DEG, amber: 0, sweep: 0 };
    this.speed = 1;
    this.span = 0;
    this.waves = [];
    this.lastWave = 0;
    this.time = 0;
    this.boot = 0; // accensione: 0 → 1 nei primi secondi
    this.started = performance.now();
    this.scale = 0;
    this.last = performance.now();
    this.resize(1);
    requestAnimationFrame((t) => this.frame(t));
  }

  resize(stageScale) {
    const scale = Math.min(stageScale * (window.devicePixelRatio || 1), 3);
    if (Math.abs(scale - this.scale) < 0.01) return;
    this.scale = scale;
    this.canvas.width = this.canvas.height = Math.round(SIZE * scale);
    const draw = { frame: drawFrame, ticks: drawTicks, rings: drawRings, disc: drawDisc, title: drawTitle };
    this.layers = Object.fromEntries(Object.entries(draw).map(([name, fn]) => [name, layer(scale, fn)]));
  }

  // Ogni strato si accende in sequenza durante l'avvio.
  shown(order) {
    return ease((this.boot * 2.6 - order * 0.28) / 0.9);
  }

  frame(now) {
    // Su schermi a 120/144 Hz il disegno non serve a più di ~60 fotogrammi al secondo: si salta il resto.
    if (now - this.last < FRAME_MIN_MS) {
      requestAnimationFrame((t) => this.frame(t));
      return;
    }
    const dt = Math.min((now - this.last) / 1000, 0.05);
    this.last = now;
    this.time += dt;
    const wasBooting = this.boot < 0.6;
    this.boot = Math.min(1, (now - this.started) / 2600); // tempo reale: anche a pochi fotogrammi al secondo
    if (wasBooting && this.boot >= 0.6) this.waves.push({ age: 0, power: 1 });

    const target = clamp(this.source());
    this.level += (target - this.level) * Math.min(1, dt * (target > this.level ? 28 : 9));
    this.speed += (SPEED[this.state] - this.speed) * Math.min(1, dt * 3);
    const span = Math.min(TAU * 0.98, (SPAN[this.state] ?? SPAN.idle) + this.level * 110 * DEG);
    this.span += (span - this.span) * Math.min(1, dt * 4);

    // radianti al secondo: gli strati alternano il verso di rotazione
    const A = this.angles;
    const thinking = this.state === "thinking";
    A.frame += 0.025 * this.speed * dt;
    A.ticks -= 0.06 * this.speed * dt;
    A.rings += 0.16 * this.speed * dt;
    A.disc += 0.035 * this.speed * dt;
    A.band += (thinking ? 2.4 : 0.05 * this.speed) * dt;
    A.amber -= (thinking ? 1.3 : 0) * dt;
    A.sweep += (thinking ? 3.2 : 0.9) * dt;

    if (this.state === "speaking" && this.level > 0.35 && this.time - this.lastWave > 0.22) {
      this.waves.push({ age: 0, power: this.level });
      this.lastWave = this.time;
    }
    this.waves = this.waves.filter((w) => (w.age += dt) < 1);

    this.draw();
    requestAnimationFrame((t) => this.frame(t));
  }

  image(name, angle, scale, alpha) {
    if (alpha <= 0) return;
    const g = this.ctx;
    const k = scale * (0.86 + 0.14 * alpha);
    g.save();
    g.globalAlpha = alpha;
    g.rotate(angle);
    g.scale(k, k);
    g.drawImage(this.layers[name], -C, -C, SIZE, SIZE);
    g.restore();
  }

  draw() {
    const g = this.ctx;
    const { level, time, angles: A } = this;
    const tint = TINT[this.state] || TINT.idle;
    const breath = 0.5 + 0.5 * Math.sin(time * 1.6);

    g.setTransform(this.scale, 0, 0, this.scale, 0, 0);
    g.clearRect(0, 0, SIZE, SIZE);
    g.translate(C, C);

    const halo = g.createRadialGradient(0, 0, 110, 0, 0, 238);
    halo.addColorStop(0, `rgba(${tint},${(0.16 + level * 0.32 + breath * 0.03) * this.shown(0)})`);
    halo.addColorStop(0.5, `rgba(${tint},${(0.05 + level * 0.12) * this.shown(0)})`);
    halo.addColorStop(1, `rgba(${tint},0)`);
    g.fillStyle = halo;
    g.beginPath();
    g.arc(0, 0, 238, 0, TAU);
    g.fill();

    this.image("frame", A.frame, 1 + level * 0.006, this.shown(0));
    this.image("ticks", A.ticks, 1 + level * 0.012, this.shown(1));
    this.drawBand(this.shown(2));
    this.image("rings", A.rings, 1 + level * 0.03, this.shown(3));
    this.drawAmber(this.shown(3));
    this.image("disc", A.disc, 1, this.shown(4));

    g.globalCompositeOperation = "lighter";
    this.drawSweep(tint, this.shown(4));
    for (const wave of this.waves) {
      const k = wave.age;
      g.beginPath();
      g.arc(0, 0, 128 + k * 110, 0, TAU);
      g.lineWidth = 1 + 3 * (1 - k);
      g.strokeStyle = `rgba(${tint},${(1 - k) * wave.power * 0.6})`;
      g.stroke();
    }
    if (level > 0.02) this.drawSpectrum(level);
    // bordo del disco che si accende con la voce
    g.beginPath();
    g.arc(0, 0, 127, 0, TAU);
    g.lineWidth = 2 + level * 7;
    g.strokeStyle = `rgba(${tint},${(0.12 + level * 0.55 + breath * 0.05) * this.shown(4)})`;
    g.stroke();
    g.globalCompositeOperation = "source-over";

    this.drawTitle(this.shown(5), level, breath);
  }

  drawBand(shown) {
    if (shown <= 0) return;
    const g = this.ctx;
    const color = BAND[this.state] || BAND.idle;
    const step = TAU / BAND_SEGMENTS;
    const gap = 0.9 * DEG;
    const span = this.span * shown;
    const start = this.angles.band;
    const voice = this.state === "speaking" ? this.level : 0;
    const comet = this.state === "thinking";

    for (let i = 0; i < BAND_SEGMENTS; i++) {
      const offset = i * step;
      const from = start + offset;
      // Parte accesa del segmento. Se non supera lo spazio fra i segmenti il settore avrebbe fine prima
      // dell'inizio e il canvas lo disegnerebbe come un anello quasi intero: succedeva quando la banda
      // tornava a riposo dopo una risposta e restava ferma appena sopra i 215°, e l'anello pulsava.
      const lit = Math.min(step, span - offset);
      if (lit <= gap) {
        sector(g, BAND_IN, BAND_OUT, from + gap / 2, from + step - gap / 2);
        g.fillStyle = `rgba(${color},.05)`;
        g.fill();
        continue;
      }
      const pos = offset / Math.max(span, 1e-3);
      // la banda si assottiglia verso la fine, come nel riferimento
      const outer = BAND_OUT - 13 * smooth(0.72, 1, pos);
      const wave = 0.5 + 0.5 * Math.sin(this.time * 3.2 - offset * 4);
      let alpha = 0.46 + 0.2 * wave + voice * 0.35 * (0.5 + 0.5 * Math.sin(i * 1.7 + this.time * 11));
      if (comet) alpha *= 0.2 + 0.8 * pos;
      sector(g, BAND_IN, outer, from + gap / 2, from + lit - gap / 2);
      g.fillStyle = `rgba(${color},${Math.min(0.95, alpha)})`;
      g.fill();
    }
    // bordi luminosi del tratto acceso
    arc(g, BAND_IN - 3, start, start + span, 1, `rgba(${color},.7)`);
    arc(g, BAND_OUT + 3, start, start + span * 0.72, 1, `rgba(${color},.45)`);
    radial(g, start, BAND_IN - 5, BAND_OUT + 5, 1.5, `rgba(${color},.9)`);
  }

  // Staffa ambra sul lato sinistro e quattro spie che si accendono in sequenza.
  drawAmber(shown) {
    if (shown <= 0) return;
    const g = this.ctx;
    const sway = Math.sin(this.time * 0.6) * 5 * DEG + this.angles.amber;
    const from = 150 * DEG + sway;
    const to = 214 * DEG + sway;
    g.save();
    g.globalAlpha = shown;
    arc(g, 147, from, to, 2.5, "rgba(255,196,64,.95)", 10, "#ffb020");
    g.shadowBlur = 10;
    g.shadowColor = "#ffb020";
    radial(g, from, 147, 157, 2.5, "rgba(255,196,64,.95)");
    radial(g, to, 147, 157, 2.5, "rgba(255,196,64,.95)");
    g.shadowBlur = 0;
    for (let i = 0; i < 4; i++) {
      const a = (-112 + i * 14) * DEG + this.angles.frame;
      const blink = 0.35 + 0.65 * Math.max(0, Math.sin(this.time * 2.4 - i * 0.55)) ** 3;
      g.beginPath();
      g.arc(Math.cos(a) * (BAND_OUT + 9), Math.sin(a) * (BAND_OUT + 9), 2.6, 0, TAU);
      g.fillStyle = `rgba(255,205,80,${blink})`;
      g.fill();
    }
    g.restore();
  }

  // Scansione rotante sopra la meccanica incisa del disco.
  drawSweep(tint, shown) {
    const g = this.ctx;
    const strength = (SWEEP[this.state] ?? SWEEP.idle) * shown;
    if (strength <= 0 || !g.createConicGradient) return;
    const sweep = g.createConicGradient(this.angles.sweep, 0, 0);
    sweep.addColorStop(0, `rgba(${tint},0)`);
    sweep.addColorStop(0.8, `rgba(${tint},0)`);
    sweep.addColorStop(1, `rgba(${tint},${strength})`);
    g.beginPath();
    g.arc(0, 0, 125, 0, TAU);
    g.fillStyle = sweep;
    g.fill();
  }

  // Barre radiali oltre la banda che seguono l'ampiezza della voce.
  drawSpectrum(level) {
    const g = this.ctx;
    g.lineWidth = 2;
    g.strokeStyle = `rgba(190,236,255,${Math.min(1, 0.2 + level)})`;
    g.beginPath();
    for (let i = 0; i < 96; i++) {
      const a = (i / 96) * TAU;
      const wobble = Math.abs(Math.sin(i * 2.3 + this.time * 7) * Math.cos(i * 0.7 - this.time * 3));
      const len = 2 + level * 18 * wobble;
      g.moveTo(Math.cos(a) * (BAND_OUT + 4), Math.sin(a) * (BAND_OUT + 4));
      g.lineTo(Math.cos(a) * (BAND_OUT + 4 + len), Math.sin(a) * (BAND_OUT + 4 + len));
    }
    g.stroke();
  }

  // La scritta centrale: si accende per ultima e pulsa con la voce.
  drawTitle(shown, level, breath) {
    if (shown <= 0) return;
    const g = this.ctx;
    const k = (0.92 + 0.08 * shown) * (1 + level * 0.05);
    g.save();
    g.scale(k, k);
    g.globalAlpha = shown * (this.boot < 1 && Math.sin(this.time * 60) > 0.6 ? 0.4 : 1); // sfarfallio d'accensione
    g.drawImage(this.layers.title, -C, -C, SIZE, SIZE);
    g.globalCompositeOperation = "lighter";
    g.globalAlpha = shown * Math.min(1, 0.12 * breath + level * 0.9);
    g.drawImage(this.layers.title, -C, -C, SIZE, SIZE);
    g.restore();
  }
}
