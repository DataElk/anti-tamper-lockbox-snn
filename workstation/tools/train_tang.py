"""trains weights for the fixed point lif core"""

import json
from pathlib import Path
import numpy as np
import torch
import torch.nn.functional as F
from ml.benchmark import TrainableSNN, spike_inputs
from workstation.tools.train_handling import development, openings, MODEL

OUT = Path("build/tang-training")


def data():
    split = json.loads(MODEL.with_suffix(".json").read_text())["openings"]
    rows = list(development())
    for fold, name, windows in openings(split, False):
        for x in windows:
            rows.append((fold, 4, x))
    s, y, x = zip(*rows)
    return np.array(s), np.array(y), np.array(x, dtype=np.int16)


def score(counts, y):
    best = counts.max(1).values
    valid = ((counts == best[:, None]).sum(1) == 1) & (best > 0)
    p = counts.argmax(1)
    hit = (p >= 2) == ((y == 2) | (y == 3))
    return (
        float((valid * hit).float().mean()),
        float(valid.float().mean()),
        float((valid * (p == y))[y < 4].float().mean()),
    )


def fit(theta, seed, x, y, train):
    torch.manual_seed(seed)
    a = torch.from_numpy(spike_inputs(x, theta)[1])
    model = TrainableSNN()
    opt = torch.optim.Adam(model.parameters(), lr=1.1)
    best = -1
    for epoch in range(100):
        for ix in torch.randperm(len(train)).split(96):
            idx = train[ix]
            labs = y[idx]
            opt.zero_grad(set_to_none=True)
            count = model(a[idx]) * 8
            scale = count.detach().sum(1, keepdim=True) * 0.08 + 1
            logits = count / scale
            main = F.cross_entropy(logits, labs, ignore_index=4)
            binary = torch.stack(
                (logits[:, :2].max(1).values, logits[:, 2:].max(1).values), dim=1
            )
            loss = (
                main * 0.6
                + F.cross_entropy(binary, ((labs == 2) | (labs == 3)).long())
                + 0.1 * F.relu(1 - count.max(1).values).mean()
            )
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1)
            opt.step()
        if epoch % 4 == 3:
            with torch.no_grad():
                ix = np.setdiff1d(np.arange(len(x)), train)
                results = score(model(a[ix]) * 8, y[ix])
                metric = results[0] + 0.35 * results[2]
                if metric > best:
                    best = metric
                    info = dict(
                        theta=theta,
                        seed=seed,
                        epoch=epoch,
                        score=metric,
                        validation=results,
                        weights=model.export_weights(),
                    )
                    (OUT / f"{theta}-{seed}.json").write_text(json.dumps(info))
    print(theta, seed, info["validation"], flush=True)


def job(args):
    torch.set_num_threads(1)
    t, seed = args
    d = np.load(OUT / "training.npz")
    fit(t, seed, d["x"], torch.from_numpy(d["y"]), np.where(d["s"] != 4)[0])


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor

    OUT.mkdir(exist_ok=True, parents=True)
    s, y, x = data()
    np.savez(OUT / "training.npz", s=s, y=y, x=x)
    with ProcessPoolExecutor(max_workers=4) as pool:
        list(pool.map(job, [(t, k) for k in (42, 74) for t in (6, 9, 12, 16)]))
