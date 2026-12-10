// Armatura 3D (Mark VII) come ologramma diagnostico, in WebGL puro senza librerie.
// Il modello è web/armor.bin (≈180 KB), generato da tools/build_armor.py a partire da un file GLB.
// Due passaggi: prima solo la profondità, poi il colore additivo; così si vede la superficie davanti e non
// l'interno. Disegna a ~30 fotogrammi al secondo: basta per un ologramma e risparmia la grafica integrata.

const ZONE_IDS = { head: 0, torso: 1, chest: 2, arms: 3, hands: 4, legs: 5 };
const COLORS = [[0.24, 0.78, 1.0], [1.0, 0.7, 0.28], [1.0, 0.36, 0.42]]; // normale, sotto sforzo, critico
const FOV = (20 * Math.PI) / 180;
const FRAME_MS = 32;

const VERTEX = `
attribute vec3 aPos;
attribute vec3 aNrm;
attribute float aZone;
uniform vec3 uLo, uSize, uCenter;
uniform vec2 uCS;
uniform float uDist, uF, uAspect;
uniform vec3 uZone[6];
varying vec3 vN;
varying vec3 vColor;
varying float vY, vCore;
void main() {
  vec3 p = uLo + (aPos + 32768.0) / 65535.0 * uSize;
  vec3 q = p - uCenter;
  vec3 r = vec3(uCS.x * q.x + uCS.y * q.z, q.y, -uCS.y * q.x + uCS.x * q.z);
  vec3 n = aNrm / 127.0;
  vN = vec3(uCS.x * n.x + uCS.y * n.z, n.y, -uCS.y * n.x + uCS.x * n.z);
  int z = int(aZone + 0.5);
  vColor = uZone[0];
  if (z == 1) vColor = uZone[1];
  if (z == 2) vColor = uZone[2];
  if (z == 3) vColor = uZone[3];
  if (z == 4) vColor = uZone[4];
  if (z == 5) vColor = uZone[5];
  vCore = z == 2 ? 1.0 : 0.0;
  vY = p.y;
  float w = uDist - r.z;
  gl_Position = vec4(uF / uAspect * r.x, uF * r.y, (w - 1.0) / 40.0 * w, w);
}`;

const FRAGMENT = `
precision mediump float;
varying vec3 vN;
varying vec3 vColor;
varying float vY, vCore;
uniform float uScan, uCore, uAlpha, uMode, uPx;
void main() {
  float facing = abs(normalize(vN).z);
  float rim = pow(1.0 - facing, 2.2);
  float band = exp(-pow((vY - uScan) * 7.0, 2.0));
  float lines = 0.7 + 0.3 * step(0.5, fract(gl_FragCoord.y / (2.0 * uPx)));
  vec3 c;
  if (uMode < 0.5) {
    c = vColor * (0.07 + 0.16 * facing + 0.75 * rim) * lines;
  } else {
    c = vColor * 0.42;
  }
  c += mix(vColor, vec3(0.85, 0.97, 1.0), 0.4) * band * (uMode < 0.5 ? 0.55 : 0.8);
  c += vec3(0.8, 0.96, 1.0) * vCore * (0.3 + 0.9 * uCore);
  c *= uAlpha;
  gl_FragColor = vec4(c, clamp(max(c.r, max(c.g, c.b)), 0.0, 1.0) * 0.8);
}`;

function compile(gl, type, source) {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
  return shader;
}

function parse(buffer) {
  const view = new DataView(buffer);
  if (String.fromCharCode(...new Uint8Array(buffer, 0, 4)) !== "JAR1") throw new Error("armor.bin non valido");
  const [vertices, triangles, edges, indexSize] = [4, 8, 12, 16].map((at) => view.getUint32(at, true));
  const floats = new Float32Array(buffer.slice(20, 20 + 24 * 4));
  const align = (n) => Math.ceil(n / 4) * 4;
  let at = 20 + 24 * 4;
  const take = (Type, count, bytes) => {
    const array = new Type(buffer, at, count);
    at += align(bytes);
    return array;
  };
  const Index = indexSize === 2 ? Uint16Array : Uint32Array;
  return {
    lo: floats.slice(0, 3),
    hi: floats.slice(3, 6),
    anchors: Array.from({ length: 6 }, (_, i) => floats.slice(6 + i * 3, 9 + i * 3)),
    pos: take(Int16Array, vertices * 3, vertices * 6),
    nrm: take(Int8Array, vertices * 3, vertices * 3),
    zone: take(Uint8Array, vertices, vertices),
    tris: take(Index, triangles * 3, triangles * 3 * indexSize),
    edges: take(Index, edges * 2, edges * 2 * indexSize),
    indexType: indexSize === 2 ? 0x1403 : 0x1405, // UNSIGNED_SHORT / UNSIGNED_INT
  };
}

export class Armor3D {
  constructor(canvas) {
    this.canvas = canvas;
    this.levels = [0, 0, 0, 0, 0, 0];
    this.core = 0.5;
    this.onAnchors = null;
    this.ready = false;
    this.scale = 1;
    this.started = performance.now();
    this.last = 0;
  }

  async load(url) {
    const gl = this.canvas.getContext("webgl", { alpha: true, premultipliedAlpha: true, antialias: true, depth: true });
    if (!gl) throw new Error("WebGL non disponibile");
    if (!gl.getExtension("OES_element_index_uint")) { /* gli indici a 16 bit bastano per il modello fornito */ }
    const response = await fetch(url);
    if (!response.ok) throw new Error(`modello non trovato (${response.status})`);
    const model = parse(await response.arrayBuffer());

    const program = gl.createProgram();
    gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    gl.useProgram(program);

    const attribute = (name, data, size, type) => {
      const buffer = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      const location = gl.getAttribLocation(program, name);
      gl.enableVertexAttribArray(location);
      gl.vertexAttribPointer(location, size, type, false, 0, 0);
    };
    attribute("aPos", model.pos, 3, gl.SHORT);
    attribute("aNrm", model.nrm, 3, gl.BYTE);
    attribute("aZone", model.zone, 1, gl.UNSIGNED_BYTE);
    const elements = (data) => {
      const buffer = gl.createBuffer();
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, data, gl.STATIC_DRAW);
      return { buffer, count: data.length };
    };
    this.triangles = elements(model.tris);
    this.edges = elements(model.edges);

    this.u = Object.fromEntries(
      ["uLo", "uSize", "uCenter", "uCS", "uDist", "uF", "uAspect", "uZone", "uScan", "uCore", "uAlpha", "uMode", "uPx"]
        .map((name) => [name, gl.getUniformLocation(program, name)]),
    );
    const size = model.hi.map((v, i) => v - model.lo[i]);
    this.center = model.lo.map((v, i) => v + size[i] / 2);
    this.height = size[1];
    this.lo = model.lo[1];
    this.anchors = model.anchors;
    gl.uniform3fv(this.u.uLo, model.lo);
    gl.uniform3fv(this.u.uSize, size);
    gl.uniform3fv(this.u.uCenter, this.center);
    this.f = 1 / Math.tan(FOV / 2);
    this.dist = (this.height / 2 + 0.12) * this.f; // l'armatura riempie l'altezza del riquadro
    gl.uniform1f(this.u.uF, this.f);
    gl.uniform1f(this.u.uDist, this.dist);
    gl.enable(gl.DEPTH_TEST);
    gl.blendFunc(gl.ONE, gl.ONE);

    this.indexType = model.indexType;
    this.gl = gl;
    this.canvas.addEventListener("webglcontextlost", (event) => {
      event.preventDefault();
      this.ready = false;
      this.onLost?.();
    });
    this.resize(this.scale);
    this.ready = true;
    requestAnimationFrame((t) => this.frame(t));
  }

  resize(stageScale) {
    this.scale = stageScale;
    const ratio = Math.min(stageScale * (window.devicePixelRatio || 1), 2);
    const width = this.canvas.clientWidth || 116;
    const height = this.canvas.clientHeight || 204;
    this.canvas.width = Math.round(width * ratio);
    this.canvas.height = Math.round(height * ratio);
    this.cssSize = [width, height];
    this.ratio = ratio;
  }

  setLevel(zone, level) {
    if (zone in ZONE_IDS) this.levels[ZONE_IDS[zone]] = level;
  }

  // Stessa trasformazione dello shader: serve a far seguire il modello alle linee di richiamo.
  project([x, y, z], cos, sin) {
    const qx = x - this.center[0];
    const qy = y - this.center[1];
    const qz = z - this.center[2];
    const rx = cos * qx + sin * qz;
    const rz = -sin * qx + cos * qz;
    const w = this.dist - rz;
    const [width, height] = this.cssSize;
    const aspect = width / height;
    return [((this.f / aspect) * rx / w * 0.5 + 0.5) * width, (0.5 - (this.f * qy / w) * 0.5) * height];
  }

  frame(now) {
    if (!this.ready) return;
    requestAnimationFrame((t) => this.frame(t));
    if (now - this.last < FRAME_MS) return;
    this.last = now;

    const gl = this.gl;
    const t = (now - this.started) / 1000;
    const angle = 0.6 * Math.sin(t * 0.33); // oscilla di ±34°: i punti d'aggancio restano sempre visibili
    const cos = Math.cos(angle);
    const sin = Math.sin(angle);
    const boot = Math.min(1, t / 1.5);
    const flicker = Math.sin(t * 37) > 0.985 ? 0.75 : 1; // instabilità olografica, rara

    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.uniform2f(this.u.uCS, cos, sin);
    gl.uniform1f(this.u.uAspect, this.canvas.width / this.canvas.height);
    gl.uniform3fv(this.u.uZone, this.levels.flatMap((level) => COLORS[level]));
    gl.uniform1f(this.u.uScan, this.lo - 0.4 + ((t % 3.6) / 3.6) * (this.height + 0.8));
    gl.uniform1f(this.u.uCore, this.core);
    gl.uniform1f(this.u.uAlpha, boot * flicker);
    gl.uniform1f(this.u.uPx, this.ratio);

    // 1) solo profondità, spinta un po' indietro perché gli spigoli vincano
    gl.colorMask(false, false, false, false);
    gl.depthMask(true);
    gl.depthFunc(gl.LESS);
    gl.enable(gl.POLYGON_OFFSET_FILL);
    gl.polygonOffset(1, 1);
    gl.disable(gl.BLEND);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.triangles.buffer);
    gl.drawElements(gl.TRIANGLES, this.triangles.count, this.indexType, 0);
    gl.disable(gl.POLYGON_OFFSET_FILL);

    // 2) superfici visibili, additive  3) spigoli
    gl.colorMask(true, true, true, true);
    gl.depthMask(false);
    gl.depthFunc(gl.LEQUAL);
    gl.enable(gl.BLEND);
    gl.uniform1f(this.u.uMode, 0);
    gl.drawElements(gl.TRIANGLES, this.triangles.count, this.indexType, 0);
    gl.uniform1f(this.u.uMode, 1);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.edges.buffer);
    gl.drawElements(gl.LINES, this.edges.count, this.indexType, 0);

    this.onAnchors?.(this.anchors.map((point) => this.project(point, cos, sin)));
  }
}
