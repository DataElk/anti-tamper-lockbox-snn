"""extra motion features for the two pass tang readout"""

import numpy as np
from .handling import richer

# tiny nudge toward slide on close votes
SLIDE_WEIGHT = 1.2


def trajectory(x):
    x = np.array(x, dtype=float)
    # zero out dc offset first
    x = x - x.mean(axis=0)
    stats = []
    for n in [4, 8, 16, 32]:
        sm = x.reshape(-1, n, 3).mean(axis=1)
        v = sm.cumsum(axis=0)
        for z in [sm, v]:
            h = z[:, :2]
            e = np.linalg.eigvalsh(h.T @ h)
            a = np.linalg.norm(h, axis=1)
            u = np.abs(z[:, 2])
            stats.extend(
                [
                    e[-1] / (1e-5 + sum(e)),
                    a.max(),
                    a.mean(),
                    np.mean(a * a),
                    np.max(u),
                    np.mean(u),
                    sum(a * a) / (1e-5 + sum(u * u)),
                    np.linalg.norm(h.sum(axis=0)) / (a.sum() + 1e-6),
                ]
            )
        stats.extend(
            [
                np.linalg.norm(sm[:, :2])
                / (np.linalg.norm(x[:, :2]) / np.sqrt(n) + 1e-5),
                np.linalg.norm(sm[:, 2])
                / (np.linalg.norm(x[:, 2]) / np.sqrt(n) + 1e-5),
            ]
        )
    return stats


def plane(x):
    stats = []
    for size in (4, 8, 16):
        w = (x - x[:8].mean(0)).reshape(-1, size, 3).mean(1)
        h = w[:, :2]
        z = w[:, 2]
        vel = h.cumsum(0)
        length = np.linalg.norm(h, axis=1)
        speed = np.linalg.norm(vel, axis=1)
        dh = np.linalg.norm(np.diff(h, axis=0), axis=1)
        dz = np.abs(np.diff(z))
        for a in (length, speed, dh, dz, abs(z)):
            stats.extend([a.max(), a.mean(), np.median(a)])
        for a, b in [(length, abs(z)), (dh, dz), (speed, abs(z.cumsum()))]:
            stats.extend([a.max() / (b.max() + 1), a.sum() / (b.sum() + 1)])
        span = np.linalg.norm(np.ptp(h, axis=0))
        stats.extend(
            [
                span,
                np.ptp(z),
                span / (np.ptp(z) + 1),
                speed[-1] / (speed.max() + 1),
                speed.max() / (length.sum() + 1),
                np.linalg.norm(vel.mean(0)) / (speed.mean() + 1),
            ]
        )
    return stats


def motion_context(xyz):
    x = np.array(xyz, dtype=float)
    return [*trajectory(x), *plane(x), *richer(x)]


def decision(scores):
    weighted = np.array(scores, dtype=float, copy=True)
    weighted[1] *= SLIDE_WEIGHT
    return int(weighted.argmax())
