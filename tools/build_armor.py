"""Converte un'armatura in formato GLB (con scheletro) nel modello leggero dell'ologramma: web/armor.bin.

    .jarvis_venv\\Scripts\\python.exe tools/build_armor.py modello.glb [--triangles 16000] [--core-y 3.82]

Cosa fa: mette il modello nella posa di riposo dello scheletro, lo riduce con una decimazione a griglia che
conserva gli spigoli (quadriche), assegna ogni vertice a una zona diagnostica in base all'osso che lo muove
(testa, busto, braccia, mani, gambe; il reattore è il cerchio sul petto all'altezza --core-y), tiene gli
spigoli vivi per le linee tecniche e scrive posizioni a 16 bit, normali a 8 bit e indici a 16 bit.
Texture, materiali e animazioni vengono scartati. Il file letto è trattato solo come dati.
Le soglie sui nomi delle ossa seguono lo scheletro Rigify (DEF-spine_00x, DEF-upper_arm…): con altri
scheletri va adattata zone_of().
"""

import argparse
import json
import os
import struct

import numpy as np

TYPES = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
COMP = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
NORM = {5120: 127, 5121: 255, 5122: 32767, 5123: 65535}

class GLB:
    def __init__(self, path):
        with open(path, "rb") as f:
            f.read(12)
            clen, _ = struct.unpack("<I4s", f.read(8)); self.doc = json.loads(f.read(clen))
            blen, _ = struct.unpack("<I4s", f.read(8)); self.bin = f.read(blen)

    def accessor(self, i):
        a = self.doc["accessors"][i]; bv = self.doc["bufferViews"][a["bufferView"]]
        dt = np.dtype(COMP[a["componentType"]]); n = TYPES[a["type"]]
        stride = bv.get("byteStride") or dt.itemsize * n
        off = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
        raw = np.frombuffer(self.bin, np.uint8, count=stride * (a["count"] - 1) + dt.itemsize * n, offset=off)
        out = np.lib.stride_tricks.as_strided(raw, (a["count"], n * dt.itemsize), (stride, 1)).copy().view(dt).reshape(a["count"], n)
        if a.get("normalized"):
            out = np.maximum(out.astype(np.float64) / NORM[a["componentType"]], -1.0)
        return out

def quat_mat(q):
    x, y, z, w = q
    return np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)], [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)], [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])

def local(node):
    if "matrix" in node: return np.array(node["matrix"]).reshape(4, 4).T
    m = np.eye(4)
    m[:3, :3] = quat_mat(node.get("rotation", [0, 0, 0, 1])) * np.array(node.get("scale", [1, 1, 1]))
    m[:3, 3] = node.get("translation", [0, 0, 0])
    return m

def world_matrices(doc, override=None):
    override = override or {}
    nodes = doc["nodes"]; W = [None] * len(nodes); parent = {}
    for i, n in enumerate(nodes):
        for c in n.get("children", []): parent[c] = i
    def get(i):
        if W[i] is None:
            L = override[i] if i in override else local(nodes[i])
            W[i] = (get(parent[i]) @ L) if i in parent else L
        return W[i]
    for i in range(len(nodes)): get(i)
    return W, parent



def rest_pose(g):
    """Applica lo scheletro nella posa di riposo: posizioni finali dei vertici, come le mostra un visualizzatore."""
    doc = g.doc
    prim = doc["meshes"][0]["primitives"][0]
    attrs = prim["attributes"]
    pos = g.accessor(attrs["POSITION"])
    tris = g.accessor(prim["indices"]).reshape(-1, 3).astype(np.int64)
    skin = doc["skins"][0]
    joints = g.accessor(attrs["JOINTS_0"]).astype(int)
    weights = g.accessor(attrs["WEIGHTS_0"])
    ibm = g.accessor(skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
    W, _ = world_matrices(doc)
    J = np.array([W[j] for j in skin["joints"]]) @ ibm
    h = np.c_[pos, np.ones(len(pos))]
    out = np.zeros((len(pos), 3))
    for k in range(4):
        out += weights[:, k:k + 1] * np.einsum("nij,nj->ni", J[joints[:, k]], h)[:, :3]
    return out, tris, skin, joints, weights


parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("glb")
parser.add_argument("--output", default=os.path.join(os.path.dirname(__file__), "..", "web", "armor.bin"))
parser.add_argument("--triangles", type=int, default=16000)
parser.add_argument("--core-y", type=float, default=3.82, help="altezza del reattore sul petto, in unità del modello")
parser.add_argument("--core-radius", type=float, default=0.12)
args = parser.parse_args()

g = GLB(args.glb)
doc = g.doc
pos, tris, skin, joints, weights = rest_pose(g)
ZONES = ["head", "torso", "chest", "arms", "hands", "legs"]

def zone_of(name):
    if any(k in name for k in ("spine_004", "spine_005", "spine_006")): return 0
    if "spine" in name: return 1
    if any(k in name for k in ("shoulder", "upper_arm", "forearm")): return 3
    if any(k in name for k in ("hand", "f_", "thumb", "palm")): return 4
    if any(k in name for k in ("thigh", "shin", "foot", "toe", "heel")): return 5
    return 1

names = [doc["nodes"][j]["name"] for j in skin["joints"]]
dom = joints[np.arange(len(pos)), weights.argmax(1)]
zone = np.array([zone_of(names[j]) for j in range(len(names))])[dom]

# reattore: zona circolare sul davanti del petto
CORE_Y = args.core_y
band = (np.abs(pos[:, 0]) < 0.05) & (np.abs(pos[:, 1] - CORE_Y) < 0.05)
cand = pos[band]; front = cand[cand[:, 2].argmax()]
core = np.array([0.0, front[1], front[2]])
print("reattore", core.round(3))
R = args.core_radius
in_core = (np.hypot(pos[:, 0], pos[:, 1] - core[1]) < R) & (pos[:, 2] > core[2] - 0.18)
zone[in_core] = 2

# quadriche per vertice
a, b, c = pos[tris[:, 0]], pos[tris[:, 1]], pos[tris[:, 2]]
n = np.cross(b - a, c - a); area = np.linalg.norm(n, axis=1) / 2; n = n / (2 * area[:, None] + 1e-15)
plane = np.c_[n, -(n * a).sum(1)]
Qf = plane[:, :, None] * plane[:, None, :] * area[:, None, None]
Qv = np.zeros((len(pos), 4, 4))
for k in range(3): np.add.at(Qv, tris[:, k], Qf)

def simplify(h):
    cell = np.floor((pos - pos.min(0)) / h).astype(np.int64)
    _, cid = np.unique(cell, axis=0, return_inverse=True); cid = cid.ravel()
    C = cid.max() + 1
    Q = np.zeros((C, 4, 4)); np.add.at(Q, cid, Qv)
    cnt = np.bincount(cid, minlength=C)[:, None]
    mean = np.zeros((C, 3)); np.add.at(mean, cid, pos); mean /= cnt
    A, rhs = Q[:, :3, :3], -Q[:, :3, 3]
    ok = np.abs(np.linalg.det(A)) > 1e-12 * (np.abs(A).max((1, 2)) ** 3 + 1e-30)
    best = mean.copy()
    sol = np.linalg.solve(A[ok] + np.eye(3) * 1e-12, rhs[ok][:, :, None])[:, :, 0]
    near = np.linalg.norm(sol - mean[ok], axis=1) < h * 0.9   # la soluzione deve restare nella cella
    idx = np.flatnonzero(ok)[near]; best[idx] = sol[near]
    t = cid[tris]
    t = t[(t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])]
    _, keep = np.unique(np.sort(t, 1), axis=0, return_index=True); t = t[np.sort(keep)]
    zc = np.zeros((C, len(ZONES))); np.add.at(zc, (cid, zone), 1)
    return best, t, zc.argmax(1)

lo, hi = 0.01, 0.2
for _ in range(18):
    h = (lo + hi) / 2; _, t, _ = simplify(h)
    lo, hi = (h, hi) if len(t) > args.triangles else (lo, h)
h = hi; V, T, Z = simplify(h)
used = np.unique(T); remap = -np.ones(len(V), int); remap[used] = np.arange(len(used))
V, T, Z = V[used], remap[T], Z[used]
print(f"cella {h:.4f}: {len(V)} vertici, {len(T)} triangoli")

# normali senza segno (superfici doppie): autovettore principale della somma n n^T
a, b, c = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
fn = np.cross(b - a, c - a)
M = np.zeros((len(V), 3, 3)); outer = fn[:, :, None] * fn[:, None, :] / (np.linalg.norm(fn, axis=1)[:, None, None] + 1e-15)
for k in range(3): np.add.at(M, T[:, k], outer)
w, vec = np.linalg.eigh(M); N = vec[:, :, 2]
N *= np.where(N[:, 2:3] < 0, -1, 1)  # verso la camera dove ambiguo
N /= np.linalg.norm(N, axis=1, keepdims=True) + 1e-12

# spigoli vivi: angolo diedro oltre la soglia o bordi
fu = fn / (np.linalg.norm(fn, axis=1, keepdims=True) + 1e-15)
E = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), 1)
F = np.tile(np.arange(len(T)), 3)
order = np.lexsort((E[:, 1], E[:, 0])); E, F = E[order], F[order]
same = np.all(E[1:] == E[:-1], 1)
starts = np.r_[True, ~same]
uniq = E[starts]; first = F[starts]; idx = np.flatnonzero(starts)
second = np.where(np.r_[same, False][idx], F[np.minimum(idx + 1, len(F) - 1)], -1)
cosang = np.where(second >= 0, np.abs((fu[first] * fu[np.maximum(second, 0)]).sum(1)), 0)
edges = uniq[cosang < np.cos(np.radians(38))]
print("spigoli", len(edges))

# punti d'aggancio delle linee di richiamo (lato destro di chi guarda, x > 0)
def pick(mask, score):
    i = np.flatnonzero(mask); return V[i[np.argmax(score[i])]]
anch = [
    pick((Z == 0) & (np.abs(V[:, 1] - 4.55) < 0.08), V[:, 0]),
    core,
    pick((Z == 1) & (np.abs(V[:, 1] - 3.25) < 0.06) & (np.abs(V[:, 0] - 0.3) < 0.08), V[:, 2]),
    pick((Z == 3) & (np.abs(V[:, 1] - 3.15) < 0.08), V[:, 0]),
    pick((Z == 4) & (V[:, 0] > 0) & (np.abs(V[:, 1] - 2.6) < 0.08), V[:, 0]),
    pick((Z == 5) & (V[:, 0] > 0) & (np.abs(V[:, 1] - 1.1) < 0.08), V[:, 0]),
]
print("agganci", np.round(anch, 2).tolist())

# scrittura: intestazione, posizioni int16, normali int8, zone uint8, indici, spigoli
lo3, hi3 = V.min(0), V.max(0)
q = np.round((V - lo3) / (hi3 - lo3) * 65535 - 32768).astype(np.int16)
nq = np.round(N * 127).astype(np.int8)
ind = T.astype(np.uint16 if len(V) < 65536 else np.uint32); ed = edges.astype(ind.dtype)
pad = lambda bts: bts + b"\0" * (-len(bts) % 4)
with open(args.output, "wb") as f:
    f.write(b"JAR1" + struct.pack("<IIII", len(V), len(T), len(edges), ind.itemsize))
    f.write(struct.pack("<6f", *lo3, *hi3) + np.asarray(anch, np.float32).tobytes())
    for part in (q.tobytes(), nq.tobytes(), Z.astype(np.uint8).tobytes(), ind.tobytes(), ed.tobytes()):
        f.write(pad(part))
print("scritto", os.path.abspath(args.output), os.path.getsize(args.output), "byte")
