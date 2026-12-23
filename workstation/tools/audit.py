"""checks dev clips for weird outliers or mislabels"""

import csv
import itertools
import json
from pathlib import Path

import numpy as np
from workstation.bridge.handling import feat
from sklearn.ensemble import (
    ExtraTreesClassifier,
    RandomForestClassifier,
    IsolationForest,
)
from sklearn.metrics import f1_score, confusion_matrix
from sklearn.neighbors import LocalOutlierFactor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

ROOT = Path(__file__).resolve().parents[2]
NAMES = ("Knock", "Slide", "Pry", "Saw")
SESSIONS = (1, 2, 3, 4)
THETA = (16, 24, 32, 64)


def load():
    clips = []
    for sid in SESSIONS:
        folder = ROOT / "ml/data/raw" / f"lock-{sid:02}"
        group = []
        for path in folder.glob("*.json"):
            c = json.loads(path.read_bytes())
            x = np.asarray(c["xyz"])
            if (
                c["session"] != folder.name
                or c["label"] not in range(4)
                or c["sample_rate_hz"] != 200
                or c["sample_units"] != "adxl345_lsb"
                or c["sw3_source"] != "physical"
                or c["schema_version"] != 1
                or c["clip_id"] != path.stem
                or x.shape != (128, 3)
                or x.dtype.kind not in "iu"
                or x.min() < -32768
                or x.max() > 32767
            ):
                raise ValueError(path)
            group.append(c)
        group.sort(key=lambda c: c["capture_utc"])
        for lab, name in enumerate(NAMES):
            sub = [c for c in group if c["label"] == lab]
            if len(sub) != 20:
                raise ValueError((sid, name, len(sub)))
            for i, c in enumerate(sub, 1):
                clips.append((sid, lab, i, c))
    return clips


def forest():
    return ExtraTreesClassifier(n_estimators=300, random_state=43, n_jobs=3)


def audit():
    clips = load()
    xyz = np.array([c["xyz"] for _, _, _, c in clips], dtype=np.int32)
    X = np.array([feat(x) for x in xyz])
    y = np.array([l for _, l, _, _ in clips])
    s = np.array([sid for sid, _, _, _ in clips])
    d = np.abs(np.diff(xyz, axis=1)).max(axis=2)
    pred = np.zeros((len(y), 3), dtype=int)
    odd = np.zeros((len(y), 2), bool)
    learning = {}
    for k in (1, 2, 3):
        scores = []
        for held in SESSIONS:
            test = s == held
            for subset in itertools.combinations([i for i in SESSIONS if i != held], k):
                train = np.isin(s, subset)
                guess = forest().fit(X[train], y[train]).predict(X[test])
                scores.append(f1_score(y[test], guess, average="macro"))
                if k == 3:
                    pred[test, 0] = guess
                    for j, model in enumerate(
                        [
                            RandomForestClassifier(
                                n_estimators=300, random_state=43, n_jobs=3
                            ),
                            make_pipeline(StandardScaler(), SVC(C=3)),
                        ],
                        1,
                    ):
                        pred[test, j] = model.fit(X[train], y[train]).predict(X[test])
        learning[k] = float(np.mean(scores))
    for lab in range(4):
        mask = y == lab
        normal = StandardScaler().fit_transform(X[mask])
        # flag the weirdest clips per class for manual review
        for j, model in enumerate(
            [
                IsolationForest(random_state=43, contamination=0.1),
                LocalOutlierFactor(n_neighbors=10, contamination=0.1),
            ]
        ):
            odd[mask, j] = model.fit_predict(normal) == -1
    rows = []
    for n, (sid, lab, i, c) in enumerate(clips):
        step = d[n]
        votes = pred[n]
        consensus = bool(np.all(votes == votes[0]) and votes[0] != lab)
        flags = []
        if consensus:
            flags.append("all predict " + NAMES[votes[0]])
        if odd[n].all():
            flags.append("both outlier detectors")
        if step.argmax() + 1 >= 120:
            flags.append("late peak")
        if lab == 3 and step[-64:].max() < 16:
            flags.append("quiet second half")
        if lab == 2 and step[31:].max() < 16:
            flags.append("early burst only")
        if np.abs(xyz[n]).max() >= 4095:
            flags.append("possible saturation")
        rows.append(
            dict(
                session=c["session"],
                label=NAMES[lab],
                take=i,
                review=" | ".join(flags),
                peak_lsb=int(step.max()),
                peak_index=int(step.argmax() + 1),
                pre_peak=int(step[:7].max()),
                **{f"ticks_{t}": int((step >= t).sum()) for t in THETA},
                extra_trees=NAMES[votes[0]],
                random_forest=NAMES[votes[1]],
                svm=NAMES[votes[2]],
                iso=int(odd[n, 0]),
                lof=int(odd[n, 1]),
                clip_id=c["clip_id"],
            )
        )
    report = dict(
        unique_xyz=len({v.tobytes() for v in xyz}),
        max_abs=int(np.abs(xyz).max()),
        pre_onset_step_percentiles=np.percentile(d[:, :7], [50, 95, 99, 100]).tolist(),
        learning_curve=learning,
        labels=NAMES,
        zero_ticks={
            t: [int((d[y == l].max(axis=1) < t).sum()) for l in range(4)] for t in THETA
        },
    )
    for sid in (0, *SESSIONS):
        mask = s == sid if sid else s > 0
        a = y[mask]
        b = pred[mask, 0]
        report[f"fold_{sid}"] = dict(
            f1=f1_score(a, b, average="macro"),
            matrix=confusion_matrix(a, b).tolist(),
            recall=float((b[a >= 2] >= 2).mean()),
            precision=float((a[b >= 2] >= 2).mean()),
        )
    dest = ROOT / "ml/checkpoints/lockbox/development-audit"
    dest.mkdir(exist_ok=True, parents=True)
    with (dest / "clips.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    (dest / "summary.json").write_text(json.dumps(report, indent=2))
    print(report)
    for r in rows:
        if r["review"]:
            print(r["session"][-1], r["label"], r["take"], r["review"])


if __name__ == "__main__":
    audit()
