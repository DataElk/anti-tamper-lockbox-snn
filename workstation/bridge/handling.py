"""host extra trees classifier on raw motion"""

from pathlib import Path
import numpy as np
from .guided import Guided

MODEL = Path(__file__).resolve().parents[1] / "models/handling.npz"
LABELS = ("Knock", "Slide", "Pry", "Saw", "Opening")


def feat(x):
    d = np.diff(x, axis=0)
    r = []
    for a in [x - x[:8].mean(0), d]:
        for y in [a, a[:, :2], a[:, 2:]]:
            mag = np.linalg.norm(y, axis=1)
            v = mag / (mag.max() + 1e-8)
            e = np.array([np.sum(z * z) for z in np.array_split(mag, 8)])
            e = e / (e.sum() + 1e-8)
            ps = np.sum(abs(np.fft.rfft(y - y.mean(0), axis=0)) ** 2, axis=1)[1:]
            ps = ps / (ps.sum() + 1e-8)
            r.extend(
                [
                    mag.max(),
                    mag.mean(),
                    mag.std(),
                    v.mean(),
                    v.std(),
                    np.argmax(v),
                    sum(v > 0.1),
                    sum(v > 0.3),
                    sum(v > 0.6),
                    sum(v > 0.8),
                    max(e),
                    np.dot(e, e),
                    ps.max(),
                    np.argmax(ps),
                    np.dot(ps, ps),
                    np.sum(ps * np.arange(len(ps))),
                    *e,
                    *[b.sum() for b in np.array_split(ps, 8)],
                ]
            )
        r.extend(np.std(a, axis=0))
        r.extend(np.ptp(a, axis=0))
    return r


def richer(x):
    out = feat(x)
    z = x - x[:8].mean(axis=0)
    for w in (z, np.diff(z, axis=0)):
        mag = np.linalg.norm(w, axis=1)
        out.extend(np.linalg.eigvalsh(np.cov(w.T)) / (np.var(w, axis=0).sum() + 1e-8))
        for v in [*w.T, mag]:
            a = np.abs(v)
            energy = np.sum(v * v) + 1e-8
            out.extend(np.percentile(a, [10, 25, 50, 75, 90, 95, 99]))
            out.extend(
                [
                    v.min(),
                    v.max(),
                    np.mean(v),
                    np.std(v),
                    np.argmax(a),
                    np.sum(np.diff(np.sign(v)) != 0),
                    np.sum(a > 8),
                    np.sum(a > 16),
                    np.sum(a > 32),
                    np.sum(a > 64),
                    np.max(a) / (np.mean(a) + 1e-6),
                    energy / (np.sum(mag * mag) + 1e-8),
                ]
            )
            p = np.abs(np.fft.rfft(v - v.mean()))[1:] ** 2
            p /= np.sum(p) + 1e-8
            out.extend(
                [
                    np.sum(p[:4]),
                    np.sum(p[:12]),
                    np.sum(p[32:]),
                    np.max(p),
                    np.argmax(p),
                    -np.sum(p * np.log(p + 1e-9)),
                ]
            )
            for lag in (1, 2, 3, 4, 8, 16):
                out.append(np.dot(v[:-lag], v[lag:]) / energy)
        for t in [6, 12, 24, 48]:
            a = np.flatnonzero(mag >= t)
            out.extend(
                [
                    len(a),
                    a[0] if len(a) else -1,
                    a[-1] if len(a) else -1,
                    np.max(np.diff(a)) if len(a) > 1 else 0,
                ]
            )
    return out


class Handling:
    def __init__(self, path=MODEL):
        with np.load(path, allow_pickle=False) as data:
            if data["version"].item() != 1 or tuple(data["labels"]) != LABELS:
                raise ValueError("Incompatible motion classifier")
            self.root, self.left, self.right, self.index, self.threshold, self.prob = [
                data[key]
                for key in ("root", "left", "right", "index", "threshold", "prob")
            ]
        self.gate = Guided()

    def scores(self, xyz):
        return self.feature_scores(richer(np.asarray(xyz, dtype=float)))

    def feature_scores(self, features):
        row = np.asarray(features, dtype=np.float32)
        nodes = self.root.copy()
        for _ in range(128):
            branch = self.left[nodes] >= 0
            if not branch.any():
                return self.prob[nodes].mean(axis=0)
            live = nodes[branch]
            nodes[branch] = np.where(
                row[self.index[live]] <= self.threshold[live],
                self.left[live],
                self.right[live],
            )
        raise ValueError("Invalid forest depth")

    def feed(self, first, rows):
        for i, row in enumerate(rows):
            take = self.gate.feed(first + i, row[:3], 0, 0)
            if take:
                label = int(self.scores(take.xyz).argmax())
                return dict(
                    pred=label,
                    name=LABELS[label],
                    origin="Host Extra Trees",
                    attack=label in (2, 3),
                )
