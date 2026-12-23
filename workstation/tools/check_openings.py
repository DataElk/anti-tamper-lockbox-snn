"""checks false alarms on normal opening clips"""

import json
import numpy as np

from workstation.bridge.openings import STYLES, SAMPLES, HZ
from workstation.tools.audit import ROOT, feat, load, forest


def read_opening(path):
    c = json.loads(path.read_bytes())
    a = np.asarray(c["xyz"])
    if (
        c["schema"] != "lockbox.opening.v1"
        or c["sample_rate_hz"] != HZ
        or c["sample_units"] != "adxl345_lsb"
        or c["style"] not in STYLES
        or path.stem != f"{c['style']}-{c['clip_id']}"
        or a.shape != (SAMPLES, 3)
        or a.dtype.kind not in "iu"
        or a.min() < -32768
        or a.max() > 32767
    ):
        raise ValueError(path)
    return c["style"], a.astype(np.int32)


def development_model():
    clips = [c for _, _, _, c in load()]
    for name in ("extra-01", "extra-02"):
        for path in sorted((ROOT / "ml/data/raw" / name).glob("*.json")):
            c = json.loads(path.read_bytes())
            if (
                c["session"] != name
                or c["label"] not in range(4)
                or c["sample_rate_hz"] != HZ
                or c["sample_units"] != "adxl345_lsb"
                or c["sw3_source"] != "physical"
                or np.shape(c["xyz"]) != (128, 3)
            ):
                raise ValueError(path)
            clips.append(c)
    print(f"Training Extra Trees on {len(clips)} development clips")
    return forest().fit(
        [feat(np.asarray(c["xyz"], dtype=float)) for c in clips],
        [c["label"] for c in clips],
    )


def evaluate(paths):
    # one tamper hit in any moving window flags the whole opening
    rows = []
    features = []
    for path in sorted(paths):
        style, xyz = read_opening(path)
        start = len(features)
        for i in range(0, len(xyz) - 127, 64):
            window = xyz[i : i + 128]
            if np.abs(np.diff(window, axis=0)).max() >= 16:
                features.append(feat(window))
        rows.append((path.name, style, start, len(features)))
    predictions = development_model().predict(features) if features else np.array([])
    return [
        dict(
            file=name,
            style=style,
            windows=b - a,
            flagged=bool((predictions[a:b] >= 2).any()),
        )
        for name, style, a, b in rows
    ]


def main():
    rows = evaluate((ROOT / "workstation/captures/openings").glob("*.json"))
    if not rows:
        print("No openings saved yet.")
        return
    print("Offline screen, 128 samples, stride 64, minimum step 16 LSB")
    for style in STYLES:
        group = [r for r in rows if r["style"] == style]
        print(
            style,
            len(group),
            "takes,",
            sum(r["flagged"] for r in group),
            "flagged,",
            sum(not r["windows"] for r in group),
            "without active windows",
        )
    dest = ROOT / "ml/checkpoints/lockbox/development-audit/openings.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(rows, indent=2))
    print(dest)


if __name__ == "__main__":
    main()
