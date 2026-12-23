"""trains and scores the motion classifier"""

import argparse
import json
from pathlib import Path
import numpy as np
from sklearn.metrics import confusion_matrix, f1_score
from workstation.tools.check_openings import read_opening, STYLES
from workstation.tools.audit import ROOT, load, forest
from workstation.bridge.handling import Handling, richer, LABELS, MODEL
from workstation.bridge.guided import Guided, QUIET


def recorded(name):
    folder = ROOT / "ml/data/raw" / name
    for p in sorted(folder.glob("*.json")):
        c = json.loads(p.read_bytes())
        x = np.array(c["xyz"])
        if (
            c["session"] != name
            or c["label"] not in range(4)
            or x.shape != (128, 3)
            or x.dtype.kind not in "iu"
            or c["sample_rate_hz"] != 200
            or c["sample_units"] != "adxl345_lsb"
            or c["sw3_source"] != "physical"
        ):
            raise ValueError(p)
        yield c["label"], x.astype(float)


def development():
    for sid, l, _, c in load():
        yield sid, l, np.array(c["xyz"], float)
    for name in ("extra-01", "extra-02"):
        for l, x in recorded(name):
            yield 0, l, x


def groups():
    groups = {}
    for style in STYLES:
        files = sorted(
            (ROOT / "workstation/captures/openings").glob(style + "-*.json"),
            key=lambda p: json.loads(p.read_bytes())["capture_utc"],
        )
        if len(files) != 20:
            raise ValueError(f"Expected 20 openings for {style}")
        groups[style] = [p.name for p in files]
    return groups


def events(x):
    # pretend the box was already sitting still at start
    gate = Guided()
    for i, v in enumerate([x[0].tolist()] * QUIET + x.tolist()):
        take = gate.feed(i, v, 0, 0)
        if take:
            yield np.array(take.xyz, float)


def openings(split, final):
    for style, files in split.items():
        for i, name in enumerate(files):
            if final != (i >= 16):
                continue
            actual, x = read_opening(ROOT / "workstation/captures/openings" / name)
            if actual != style:
                raise ValueError(name)
            yield i // 4 + 1, name, list(events(x))


def metrics(y, p):
    real = np.isin(y, [2, 3])
    alarm = np.isin(p, [2, 3])
    return dict(
        labels=LABELS,
        matrix=confusion_matrix(y, p, labels=range(5)).tolist(),
        macro_f1=float(
            f1_score(y, p, labels=range(4), average="macro", zero_division=0)
        ),
        detected=int(alarm[real].sum()),
        attacks=int(real.sum()),
        false_alarms=int(alarm[~real].sum()),
        benign=int((~real).sum()),
    )


def export(m, path):
    trees = [e.tree_ for e in m.estimators_]
    roots = np.cumsum([0] + [t.node_count for t in trees[:-1]])

    def links(key):
        return np.concatenate(
            [
                np.where(getattr(t, key) < 0, -1, getattr(t, key) + n)
                for t, n in zip(trees, roots)
            ]
        ).astype("i4")

    values = np.concatenate([t.value[:, 0, :] for t in trees])
    np.savez_compressed(
        path,
        version=1,
        labels=LABELS,
        root=roots,
        left=links("children_left"),
        right=links("children_right"),
        index=np.concatenate([t.feature for t in trees]).astype("i4"),
        threshold=np.concatenate([t.threshold for t in trees]),
        prob=values / values.sum(axis=1, keepdims=True),
    )


def train():
    split = groups()
    data = list(development())
    ids = [""] * len(data)
    for fold, name, windows in openings(split, False):
        for x in windows:
            data.append((fold, 4, x))
            ids.append(name)
    folds, labels, raw = zip(*data)
    s = np.array(folds)
    y = np.array(labels)
    ids = np.array(ids)
    X = np.array([richer(x) for x in raw])
    pred = np.zeros(len(y), int)
    for k in range(1, 5):
        pred[s == k] = forest().fit(X[s != k], y[s != k]).predict(X[s == k])
    val = (s != 0) & (y != 4)
    report = metrics(y[val], pred[val])
    report.update(
        training_counts=np.bincount(y).tolist(),
        openings_flagged=len(set(ids[(y == 4) & np.isin(pred, [2, 3])])),
        openings_scored=len(set(ids[y == 4])),
    )
    model = forest().fit(X, y)
    MODEL.parent.mkdir(exist_ok=True, parents=True)
    tmp = MODEL.with_suffix(".tmp.npz")
    export(model, tmp)
    runtime = Handling(tmp)
    np.testing.assert_allclose(
        [runtime.scores(x) for x in raw], model.predict_proba(X), atol=1e-10
    )
    MODEL.with_suffix(".json").write_text(
        json.dumps(dict(openings=split, development=report), indent=2)
    )
    tmp.replace(MODEL)
    print(report, MODEL)


def evaluate():
    model = Handling()
    split = json.loads(MODEL.with_suffix(".json").read_text())["openings"]
    y, raw = zip(*recorded("lock-05"))
    if np.bincount(y, minlength=4).tolist() != [20] * 4:
        raise ValueError("Check blind session counts")
    pred = [int(model.scores(x).argmax()) for x in raw]
    report = metrics(np.array(y), np.array(pred))
    report["openings"] = {}
    for _, name, windows in openings(split, True):
        report["openings"][name] = [int(model.scores(x).argmax()) for x in windows]
    report["opening_false_alarms"] = sum(
        any(i in (2, 3) for i in preds) for preds in report["openings"].values()
    )
    print({k: v for k, v in report.items() if k != "openings"})
    MODEL.with_suffix(".evaluation.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluate", action="store_true")
    args = parser.parse_args()
    evaluate() if args.evaluate else train()
