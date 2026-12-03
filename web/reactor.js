// Reattore centrale: anelli pre-disegnati una sola volta e poi solo ruotati,
// così il costo per fotogramma resta basso anche su grafica integrata.

const SIZE = 444;
const C = SIZE / 2;
const TAU = Math.PI * 2;

const SPEED = { idle: 1, listening: 1.7, thinking: 3.6, speaking: 2.1, error: 0.4 };

function layer(scale, draw) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = Math.round(SIZE * scale);
  const g = canvas.getContext("2d");
  g.scale(scale, scale);
  g.translate(C, C);
  draw(g);
  return canvas;
}

function arc(g, radius, from, to, width, color, glow = 0) {
  g.beginPath();
  g.arc(0, 0, radius, from, to);
  g.lineWidth = width;
  g.strokeStyle = color;
  g.shadowBlur = glow;
  g.shadowColor = "#2aa8ff";
  g.stroke();
}

function segments(g, radius, count, fill, width, color, glow = 0) {
  const step = TAU / count;
  for (let i = 0; i < count; i++) arc(g, radius, i * step, i * step + step * fill, width, color, glow);
}

function sector(g, inner, outer, from, to) {
  g.beginPath();
  g.arc(0, 0, outer, from, to);
  g.arc(0, 0, inner, to, from, true);
  g.closePath();
}

function drawOuter(g) {
  arc(g, 202, 0, TAU, 1, "rgba(42,168,255,.45)");
  [[0.15, 1.2], [1.75, 2.55], [3.35, 4.4], [5.0, 5.75]].forEach(([a, b]) => arc(g, 209, a, b, 2.5, "#2aa8ff", 8));
  for (let i = 0; i < 180; i++) {
    const a = (i / 180) * TAU;
    const len = i % 15 === 0 ? 9 : 4;
    g.beginPath();
    g.moveTo(Math.cos(a) * 192, Math.sin(a) * 192);
    g.lineTo(Math.cos(a) * (192 - len), Math.sin(a) * (192 - len));
    g.lineWidth = 1;
    g.strokeStyle = i % 15 === 0 ? "rgba(150,215,255,.9)" : "rgba(42,168,255,.4)";
    g.stroke();
  }
}

function drawMiddle(g) {
  arc(g, 176, 0, TAU, 1, "rgba(42,168,255,.3)");
  [[-1.45, -1.05], [-0.95, -0.82], [0.55, 0.95], [2.3, 2.42], [3.55, 4.15]].forEach(([a, b], i) => {
    arc(g, 168, a, b, 11, i % 2 ? "rgba(42,168,255,.55)" : "#38b6ff", 12);
  });
  segments(g, 168, 90, 0.35, 5, "rgba(42,168,255,.25)");
  arc(g, 158, 0.4, 2.9, 1.5, "#2aa8ff", 5);
  arc(g, 158, 3.4, 5.9, 1.5, "#2aa8ff", 5);
}

function drawCoils(g) {
  const count = 10;
  const step = TAU / count;
  for (let i = 0; i < count; i++) {
    const from = i * step + 0.055;
    const to = (i + 1) * step - 0.055;
    const fill = g.createRadialGradient(0, 0, 80, 0, 0, 138);
    fill.addColorStop(0, "rgba(215,244,255,.95)");
    fill.addColorStop(0.35, "rgba(66,180,255,.85)");
    fill.addColorStop(1, "rgba(8,60,140,.45)");
    sector(g, 96, 132, from, to);
    g.fillStyle = fill;
    g.shadowBlur = 16;
    g.shadowColor = "#2aa8ff";
    g.fill();
    g.shadowBlur = 0;
    g.lineWidth = 1.2;
    g.strokeStyle = "rgba(170,226,255,.8)";
    g.stroke();
    // feritoie scure all'interno di ogni bobina
    for (let k = 1; k < 4; k++) arc(g, 96 + k * 9, from + 0.05, to - 0.05, 1.5, "rgba(1,14,34,.65)");
  }
  segments(g, 143, 120, 0.5, 6, "rgba(42,168,255,.35)");
  arc(g, 150, 0, TAU, 1, "rgba(120,205,255,.55)", 4);
}

function drawInner(g) {
  arc(g, 90, 0, TAU, 2, "rgba(160,224,255,.9)", 14);
  segments(g, 81, 36, 0.6, 8, "rgba(60,170,255,.75)", 6);
  arc(g, 70, 0, TAU, 1, "rgba(42,168,255,.6)");
  segments(g, 62, 3, 0.72, 5, "#8fd6ff", 10);
}

export class Reactor {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.state = "idle";
    this.level = 0;
    this.source = () => 0;
    this.angles = [0, 0, 0, 0];
    this.speed = 1;
    this.waves = [];
    this.lastWave = 0;
    this.time = 0;
    this.last = performance.now();
    this.resize(1);
    requestAnimationFrame((t) => this.frame(t));
  }

  resize(stageScale) {
    const scale = Math.min(stageScale * (window.devicePixelRatio || 1), 3);
    if (Math.abs(scale - this.scale) < 0.01) return;
    this.scale = scale;
    this.canvas.width = this.canvas.height = Math.round(SIZE * scale);
    this.layers = [drawOuter, drawMiddle, drawCoils, drawInner].map((draw) => layer(scale, draw));
  }

  frame(now) {
    const dt = Math.min((now - this.last) / 1000, 0.05);
    this.last = now;
    this.time += dt;

    const target = Math.max(0, Math.min(1, this.source()));
    this.level += (target - this.level) * Math.min(1, dt * (target > this.level ? 28 : 9));
    this.speed += (SPEED[this.state] - this.speed) * Math.min(1, dt * 3);

    // radianti al secondo: gli anelli alternano il verso di rotazione
    [0.07, -0.13, 0.22, -0.55].forEach((base, i) => {
      this.angles[i] = (this.angles[i] + base * this.speed * dt) % TAU;
    });

    if (this.state === "speaking" && this.level > 0.35 && this.time - this.lastWave > 0.22) {
      this.waves.push({ age: 0, power: this.level });
      this.lastWave = this.time;
    }
    this.waves = this.waves.filter((w) => (w.age += dt) < 0.9);

    this.draw();
    requestAnimationFrame((t) => this.frame(t));
  }

  draw() {
    const g = this.ctx;
    const { level, time } = this;
    const breath = 0.5 + 0.5 * Math.sin(time * 1.7);
    const tint = { listening: "69,240,181", error: "255,93,108", thinking: "120,170,255" }[this.state] || "42,168,255";

    g.setTransform(this.scale, 0, 0, this.scale, 0, 0);
    g.clearRect(0, 0, SIZE, SIZE);
    g.translate(C, C);

    const halo = g.createRadialGradient(0, 0, 20, 0, 0, 215);
    halo.addColorStop(0, `rgba(${tint},${0.30 + level * 0.45 + breath * 0.05})`);
    halo.addColorStop(0.55, `rgba(${tint},${0.07 + level * 0.18})`);
    halo.addColorStop(1, `rgba(${tint},0)`);
    g.fillStyle = halo;
    g.beginPath();
    g.arc(0, 0, 215, 0, TAU);
    g.fill();

    const pulse = [0.008, 0.018, 0.065, 0.12];
    this.layers.forEach((image, i) => {
      g.save();
      g.rotate(this.angles[i]);
      const s = 1 + level * pulse[i];
      g.scale(s, s);
      g.drawImage(image, -C, -C, SIZE, SIZE);
      g.restore();
    });

    g.globalCompositeOperation = "lighter";

    for (const wave of this.waves) {
      const k = wave.age / 0.9;
      g.beginPath();
      g.arc(0, 0, 60 + k * 155, 0, TAU);
      g.lineWidth = 1 + 3 * (1 - k);
      g.strokeStyle = `rgba(${tint},${(1 - k) * wave.power * 0.7})`;
      g.stroke();
    }

    // barre radiali che seguono l'ampiezza della voce
    if (level > 0.02) {
      g.lineWidth = 2;
      g.strokeStyle = `rgba(190,232,255,${Math.min(1, 0.25 + level)})`;
      g.beginPath();
      for (let i = 0; i < 72; i++) {
        const a = (i / 72) * TAU;
        const wobble = Math.abs(Math.sin(i * 2.3 + time * 7) * Math.cos(i * 0.7 - time * 3));
        const len = 2 + level * 26 * wobble;
        g.moveTo(Math.cos(a) * 152, Math.sin(a) * 152);
        g.lineTo(Math.cos(a) * (152 + len), Math.sin(a) * (152 + len));
      }
      g.stroke();
    }

    const radius = 58 + level * 30 + breath * 2.5;
    const core = g.createRadialGradient(0, 0, 0, 0, 0, radius);
    core.addColorStop(0, "rgba(255,255,255,1)");
    core.addColorStop(0.28, `rgba(215,244,255,${0.85 + level * 0.15})`);
    core.addColorStop(0.6, `rgba(${tint},${0.6 + level * 0.3})`);
    core.addColorStop(1, `rgba(${tint},0)`);
    g.fillStyle = core;
    g.beginPath();
    g.arc(0, 0, radius, 0, TAU);
    g.fill();
    g.globalCompositeOperation = "source-over";

    // punti cardinali fissi, come nel riferimento
    for (const [x, y, big] of [[0, -197, true], [197, 0], [0, 197], [-197, 0]]) {
      g.beginPath();
      g.arc(x, y, big ? 9 : 4.5, 0, TAU);
      g.fillStyle = big ? "#03142c" : "#8fd6ff";
      g.shadowBlur = 10;
      g.shadowColor = "#2aa8ff";
      g.fill();
      if (big) {
        g.lineWidth = 2.5;
        g.strokeStyle = "#8fd6ff";
        g.stroke();
        g.beginPath();
        g.arc(x, y, 3, 0, TAU);
        g.fillStyle = "#d6f1ff";
        g.fill();
      }
      g.shadowBlur = 0;
    }
  }
}
