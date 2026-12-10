// Sfondo "tavola tecnica" dietro il reattore: si disegna una volta (e a ogni ridimensionamento), poi resta ferma.

const W = 1280;
const H = 720;
const CX = 640;
const CY = 300;
const INK = "90,200,255";

// Generatore pseudo-casuale con seme fisso: lo schema è sempre lo stesso.
function random(seed) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const LABELS = [
  "TOP SECRET CLEARANCE", "MARK IV · ARC REACTOR", "NUCLEO Ø 2.40", "RIF. 47-B/SI", "FLUSSO 3 GJ/s",
  "TAVOLA 07", "NON DIVULGARE", "TOLL. ±0.02", "BOBINA TOROIDALE", "SCALA 1:4", "REV. 4.0", "SEZ. A-A",
];

export function drawBlueprint(canvas, stageScale) {
  const ratio = Math.min(stageScale * (window.devicePixelRatio || 1), 2);
  canvas.width = Math.round(W * ratio);
  canvas.height = Math.round(H * ratio);
  const g = canvas.getContext("2d");
  g.scale(ratio, ratio);
  const rand = random(47);
  const ink = (alpha, width = 1) => {
    g.strokeStyle = `rgba(${INK},${alpha})`;
    g.lineWidth = width;
  };

  // griglia fine e maggiore
  for (const [step, alpha] of [[16, 0.03], [80, 0.06]]) {
    ink(alpha);
    g.beginPath();
    for (let x = 0; x <= W; x += step) { g.moveTo(x + 0.5, 0); g.lineTo(x + 0.5, H); }
    for (let y = 0; y <= H; y += step) { g.moveTo(0, y + 0.5); g.lineTo(W, y + 0.5); }
    g.stroke();
  }

  // assi del reattore con tacche di quota
  ink(0.13);
  g.setLineDash([7, 5]);
  g.beginPath();
  g.moveTo(320, CY); g.lineTo(960, CY);
  g.moveTo(CX, 40); g.lineTo(CX, 570);
  g.stroke();
  g.setLineDash([]);
  g.beginPath();
  for (let d = -300; d <= 300; d += 12) {
    const len = d % 60 === 0 ? 6 : 3;
    g.moveTo(CX + d, CY - len); g.lineTo(CX + d, CY + len);
  }
  g.stroke();

  for (const [r, alpha, dash] of [[258, 0.12, [2, 6]], [288, 0.08, []], [326, 0.05, [16, 9]]]) {
    ink(alpha);
    g.setLineDash(dash);
    g.beginPath();
    g.arc(CX, CY, r, 0, Math.PI * 2);
    g.stroke();
  }
  g.setLineDash([]);

  // tavole tecniche con angoli marcati
  const plate = (x, y, w, h, alpha) => {
    ink(alpha);
    g.strokeRect(x + 0.5, y + 0.5, w, h);
    ink(alpha * 2.4, 1.5);
    g.beginPath();
    for (const [px, py, sx, sy] of [[x, y, 1, 1], [x + w, y, -1, 1], [x, y + h, 1, -1], [x + w, y + h, -1, -1]]) {
      g.moveTo(px + sx * 10, py); g.lineTo(px, py); g.lineTo(px, py + sy * 10);
    }
    g.stroke();
  };
  plate(452, 64, 376, 276, 0.07);
  plate(330, 150, 170, 230, 0.05);
  plate(772, 120, 180, 260, 0.05);
  plate(520, 410, 260, 120, 0.06);

  // pezzi meccanici: profili, fori e quote
  for (let n = 0; n < 9; n++) {
    const x = 330 + rand() * 610;
    const y = 60 + rand() * 470;
    if (Math.hypot(x - CX, y - CY) < 215) continue; // il centro resta pulito
    ink(0.1 + rand() * 0.06);
    g.beginPath();
    let px = x;
    let py = y;
    g.moveTo(px, py);
    for (let k = 0; k < 5; k++) {
      if (k % 2) px += (rand() - 0.5) * 90; else py += (rand() - 0.5) * 70;
      g.lineTo(px, py);
    }
    g.stroke();
    for (let k = 0; k < 2; k++) {
      g.beginPath();
      g.arc(x + (rand() - 0.5) * 60, y + (rand() - 0.5) * 50, 3 + rand() * 9, 0, Math.PI * 2);
      g.stroke();
    }
  }

  // quota orizzontale sopra il reattore
  ink(0.16);
  g.beginPath();
  g.moveTo(412, 52); g.lineTo(868, 52);
  g.moveTo(412, 46); g.lineTo(412, 58);
  g.moveTo(868, 46); g.lineTo(868, 58);
  g.stroke();

  // etichette
  g.font = "7px Consolas, monospace";
  g.fillStyle = `rgba(${INK},.3)`;
  g.fillText("Ø 456", CX - 12, 49);
  const spots = [[336, 142], [460, 60], [776, 112], [524, 404], [884, 398], [336, 396], [700, 548], [790, 270], [338, 260]];
  spots.forEach(([x, y], i) => g.fillText(LABELS[i % LABELS.length], x, y));
  for (let n = 0; n < 14; n++) {
    const x = 330 + rand() * 600;
    const y = 70 + rand() * 470;
    if (Math.hypot(x - CX, y - CY) < 235) continue;
    g.fillText(`${(rand() * 99).toFixed(2)}`, x, y);
  }
}
