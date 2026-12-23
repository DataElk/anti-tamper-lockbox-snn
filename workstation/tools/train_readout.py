"""trains and exports the extra trees readout for the tang snn"""

import numpy as np
from workstation.bridge.tang import inputs, reference, READOUT, PRIMARY
from workstation.tools.train_handling import (
    export,
    forest,
    MODEL,
    openings,
    development,
)
from workstation.bridge.handling import Handling
from ml import snn
from workstation.bridge.slide import motion_context, decision
import json


def features(x):
    v = []
    for theta in (8, PRIMARY):
        masks = snn.encode_deltas(x.astype(int).tolist(), theta)
        v.extend(inputs(masks, reference(masks)[0]))
    return [*v, *motion_context(x)]


def main():
    rows = list(development())
    split = json.loads(MODEL.with_suffix(".json").read_text())["openings"]
    for fold, name, windows in openings(split, False):
        for x in windows:
            rows.append((fold, 4, x))
    groups, y, x = zip(*rows)
    y = np.array(y)
    X = np.array([features(v) for v in x])
    # keep clips from the same session in the same fold
    from sklearn.metrics import confusion_matrix

    groups = np.asarray(groups)
    predicted = np.full_like(y, -1)
    for fold in range(1, 5):
        test = groups == fold
        scores = forest().fit(X[~test], y[~test]).predict_proba(X[test])
        predicted[test] = [decision(row) for row in scores]
    print("Development matrix", confusion_matrix(y[groups > 0], predicted[groups > 0]))
    m = forest().fit(X, y)
    export(m, READOUT)
    runtime = Handling(READOUT)
    np.testing.assert_allclose(
        [runtime.feature_scores(row) for row in X], m.predict_proba(X), atol=1e-10
    )
    print("Export verified:", len(X), READOUT)


if __name__ == "__main__":
    main()
