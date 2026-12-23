"""train and compare models using session splits"""

from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
from sklearn.metrics import f1_score
from sklearn.tree import DecisionTreeClassifier
from torch import nn
from torch.nn import functional as F

if __package__:
    from . import record as dataset
    from . import snn
else:
    import record as dataset
    import snn

ABSTAIN = -1
CLASSES = tuple(range(len(dataset.CLASS_NAMES)))
BATCH_SIZE = 32


@dataclass(frozen=True)
class Clip:
    session: str
    clip_id: str
    label: int
    xyz: np.ndarray


def load_clips(directory):
    clips = []
    seen = set()
    for path in sorted(directory.glob("*/*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (data["schema_version"], data["sample_rate_hz"], data["sample_units"]) != (
                dataset.SCHEMA_VERSION, dataset.SAMPLE_RATE_HZ, dataset.SAMPLE_UNITS
            ):
                raise ValueError("expected the recorder's 200 Hz ADXL345 format")
            session, clip_id, label = data["session"], data["clip_id"], data["label"]
            if not dataset.SESSION_PATTERN.fullmatch(session) or session != path.parent.name:
                raise ValueError("session must match the directory name")
            if not isinstance(clip_id, str) or not clip_id or clip_id in seen:
                raise ValueError("invalid or duplicate clip ID")
            if type(label) is not int or label not in CLASSES:
                raise ValueError("label must be 0-3")
            xyz = np.asarray(data["xyz"])
            if (xyz.shape != (snn.T_WINDOW, 3) or xyz.dtype.kind not in "iu"
                    or xyz.min() < snn.INT16_MIN or xyz.max() > snn.INT16_MAX):
                raise ValueError("expected 128 signed-int16 XYZ triples")
            clips.append(Clip(session, clip_id, label, xyz.astype(np.int16)))
            seen.add(clip_id)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{path}: {exc}") from exc
    if not clips:
        raise ValueError(f"no recorded clips under {directory}")
    return clips


def split_sessions(clips, requested, seed):
    sessions = sorted({clip.session for clip in clips})
    if len(sessions) < 2:
        raise ValueError("collect at least two sessions for a session split")
    test_sessions = set(requested or random.Random(seed).sample(sessions, max(1, len(sessions) // 4)))
    unknown = test_sessions.difference(sessions)
    if unknown:
        raise ValueError(f"unknown test session(s): {', '.join(sorted(unknown))}")
    train = np.array([clip.session not in test_sessions for clip in clips])
    if not train.any():
        raise ValueError("hold out fewer sessions so some clips remain for training")
    missing = set(CLASSES) - {clip.label for clip, selected in zip(clips, train) if selected}
    if missing:
        raise ValueError(f"training sessions lack classes {sorted(missing)}. Select --test-session explicitly.")
    return train, sorted(set(sessions) - test_sessions), sorted(test_sessions)


def spike_inputs(xyz, theta):
    masks = np.asarray([snn.encode_deltas(window, theta) for window in xyz], dtype=np.uint8)
    bits = ((masks[..., None] >> np.arange(snn.N_IN, dtype=np.uint8)) & 1).astype(np.float32)
    return masks, bits


def day1_rule(delta):
    active_ticks = (np.abs(delta) >= 64).any(axis=2).sum(axis=1)
    return np.where(active_ticks == 0, ABSTAIN, np.where(active_ticks >= 8, 2, 0))


def tree_features(xyz, delta, spikes):
    active = spikes.any(axis=2).reshape(-1, 4, snn.T_WINDOW // 4)
    return np.column_stack((
        np.ptp(xyz, axis=1),
        xyz.std(axis=1),
        np.abs(delta).mean(axis=1),
        spikes.sum(axis=1),
        active.sum(axis=2),
    ))


class ClipCNN(nn.Module):
    """small 1d conv net with mean pool readout"""

    def __init__(self, channels):
        super().__init__()
        self.conv = nn.Conv1d(channels, 12, kernel_size=7, bias=False)
        self.readout = nn.Linear(12, len(CLASSES), bias=False)

    def forward(self, inputs):
        hidden = self.conv(inputs.transpose(1, 2)).relu()
        return self.readout(hidden.mean(dim=2))


def quant_scale(values):
    maximum = float(np.abs(values).max())
    return maximum / 127 if maximum else 1.0


def quantize(values, scale):
    return np.clip(np.rint(values / scale), -127, 127).astype(np.int8)


def int8_cnn_predict(model, train_inputs, test_inputs):
    """int8 forward pass matching integer hardware math"""
    kernels = model.conv.weight.detach().numpy()
    readout = model.readout.weight.detach().numpy()
    x_scale = quant_scale(train_inputs)
    conv_scale = quant_scale(kernels)
    w_conv = quantize(kernels, conv_scale).astype(np.int32)
    w_readout = quantize(readout, quant_scale(readout)).astype(np.int32)
    with torch.no_grad():
        peak = max(float(model.conv(batch.transpose(1, 2)).relu().max())
                   for batch in torch.from_numpy(train_inputs).split(BATCH_SIZE))
    h_scale = peak / 127 if peak else 1.0
    # anything over 127 clips positive ints anyway
    shift = 24
    multiplier = round(min(x_scale * conv_scale / h_scale, 127) * (1 << shift))
    predictions = []
    for start in range(0, len(test_inputs), BATCH_SIZE):
        batch = test_inputs[start:start + BATCH_SIZE].transpose(0, 2, 1)
        x = quantize(batch, x_scale)
        patches = np.lib.stride_tricks.sliding_window_view(x, kernels.shape[2], axis=2)
        acc = np.einsum("nctk,ock->not", patches.astype(np.int32), w_conv, optimize=True)
        scaled = ((np.maximum(acc, 0).astype(np.int64) * multiplier + (1 << (shift - 1))) >> shift)
        hidden = np.minimum(scaled, 127).astype(np.int8)
        # mean divisor cancels out for argmax
        scores = hidden.sum(axis=2, dtype=np.int32) @ w_readout.T
        predictions.extend(scores.argmax(axis=1))
    return np.asarray(predictions)


def train(model, inputs, labels, epochs, lr, seed):
    x = torch.from_numpy(inputs)
    y = torch.from_numpy(labels)
    optimizer = torch.optim.Adam(model.parameters(), lr=lr)
    rng = torch.Generator().manual_seed(seed)
    for _ in range(epochs):
        for batch in torch.randperm(len(y), generator=rng).split(BATCH_SIZE):
            optimizer.zero_grad(set_to_none=True)
            F.cross_entropy(model(x[batch]), y[batch]).backward()
            optimizer.step()
    return model.eval()


def round_weights(weights):
    return weights.clamp(snn.INT8_MIN, snn.INT8_MAX).round()


def lif_spikes(synapses, shift):
    """hard spike forward pass with smooth gradient trick"""
    v = torch.zeros_like(synapses[:, 0])
    spikes = []
    for synapse in synapses.unbind(dim=1):
        leak = v * (1 - 2 ** -shift)
        leak = torch.trunc(leak).detach() + (leak - leak.detach())
        post = (leak + synapse).clamp(snn.INT16_MIN, snn.INT16_MAX)
        hard = (post >= snn.V_TH).to(post.dtype)
        soft = torch.sigmoid((post - snn.V_TH) / 12)
        spikes.append(hard + (soft - soft.detach()))
        v = post * (1 - hard)
    return torch.stack(spikes, dim=1)


class TrainableSNN(nn.Module):
    def __init__(self):
        super().__init__()
        self.ih = nn.Parameter(torch.empty(snn.N_IN, snn.N_HID).uniform_(-48, 80))
        self.ho = nn.Parameter(torch.empty(snn.N_HID, snn.N_OUT).uniform_(-48, 80))

    def forward(self, inputs):
        ih = round_weights(self.ih).detach() + (self.ih - self.ih.detach())
        ho = round_weights(self.ho).detach() + (self.ho - self.ho.detach())
        hidden = lif_spikes(inputs @ ih, snn.SHIFT_HID)
        output = lif_spikes(hidden @ ho, snn.SHIFT_OUT)
        return output.sum(dim=1) / 8

    def export_weights(self):
        return [
            *round_weights(self.ih.detach()).to(torch.int8).flatten().tolist(),
            *round_weights(self.ho.detach()).to(torch.int8).flatten().tolist(),
        ]


def score(labels, predicted):
    confusion = [[int(((labels == actual) & (predicted == guess)).sum())
                  for guess in (*CLASSES, ABSTAIN)] for actual in CLASSES]
    tamper = labels >= 2
    abstained = predicted == ABSTAIN
    tp = int((tamper & (predicted >= 2)).sum())
    fn = int(tamper.sum()) - tp
    fp = int((~tamper & ((predicted >= 2) | abstained)).sum())
    return {
        "macro_f1": float(f1_score(labels, predicted, labels=CLASSES, average="macro", zero_division=0)),
        "tamper_recall": tp / (tp + fn) if tp + fn else 0.0,
        "tamper_precision": tp / (tp + fp) if tp + fp else 0.0,
        "tamper_tp": tp,
        "tamper_fn": fn,
        "tamper_fp_conservative": fp,
        "abstentions": int(abstained.sum()),
        "confusion_columns": [*dataset.CLASS_NAMES, "ABSTAIN"],
        "confusion": confusion,
    }


def golden_records(test_clips, masks, weights):
    for clip, raster in zip(test_clips, masks):
        result = snn.run_snn(raster, weights)
        yield {
            "clip_id": clip.clip_id,
            "session": clip.session,
            "label": clip.label,
            "masks_hex": raster.tobytes().hex(),
            "counts": result.counts,
            "status_byte": result.status_byte,
            "predicted": ABSTAIN if result.abstain else result.pred_class,
            "final_v_hid": result.final_v_hid,
            "final_v_out": result.final_v_out,
        }


def benchmark(args):
    clips = load_clips(args.data_dir)
    is_train, train_sessions, test_sessions = split_sessions(clips, args.test_session, args.seed)
    is_test = ~is_train
    xyz = np.stack([clip.xyz for clip in clips])
    labels = np.asarray([clip.label for clip in clips], dtype=np.int64)
    delta = np.diff(xyz.astype(np.int32), axis=1)
    masks, spikes = spike_inputs(xyz, args.theta)
    features = tree_features(xyz.astype(np.int32), delta, spikes)
    tree = DecisionTreeClassifier(max_depth=4, random_state=args.seed)
    tree.fit(features[is_train], labels[is_train])
    predictions = {
        "day1_rule": day1_rule(delta[is_test]),
        "depth4_tree": tree.predict(features[is_test]),
    }

    torch.set_num_threads(1)
    torch.manual_seed(args.seed)
    raw = xyz.astype(np.float32)
    train_raw = raw[is_train]
    raw = (raw - train_raw.mean(axis=(0, 1))) / np.maximum(train_raw.std(axis=(0, 1)), 1)
    for name, inputs in (("raw_int8_cnn", raw), ("spike_int8_cnn", spikes)):
        model = train(ClipCNN(inputs.shape[2]), inputs[is_train], labels[is_train],
                      args.epochs, 0.005, args.seed)
        predictions[name] = int8_cnn_predict(model, inputs[is_train], inputs[is_test])

    model = train(TrainableSNN(), spikes[is_train], labels[is_train], args.epochs, 0.75, args.seed)
    weights = model.export_weights()
    golden = list(golden_records((clip for clip, held_out in zip(clips, is_test) if held_out),
                                 masks[is_test], weights))
    with torch.no_grad():
        forward_counts = torch.cat([model(batch) * 8
                                    for batch in torch.from_numpy(spikes[is_test]).split(BATCH_SIZE)])
    if not np.array_equal(forward_counts.numpy(), [row["counts"] for row in golden]):
        raise RuntimeError("trained SNN and bit-exact reference counts differ")
    predictions["fixed_point_snn"] = np.asarray([row["predicted"] for row in golden])
    report = {
        "seed": args.seed,
        "epochs": args.epochs,
        "theta_lsb": args.theta,
        "train_sessions": train_sessions,
        "test_sessions": test_sessions,
        "n_train": int(is_train.sum()),
        "n_test": int(is_test.sum()),
        "labels": dataset.CLASS_NAMES,
        "train_support": np.bincount(labels[is_train], minlength=len(CLASSES)).tolist(),
        "test_support": np.bincount(labels[is_test], minlength=len(CLASSES)).tolist(),
        "models": {name: score(labels[is_test], predicted) for name, predicted in predictions.items()},
    }
    return report, weights, golden


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data-dir", type=Path, default=Path("ml/data/raw"))
    cli.add_argument("--out-dir", type=Path, default=Path("ml/checkpoints/benchmark"))
    cli.add_argument("--test-session", action="append", type=str.lower,
                     help="hold out the named session (repeatable). Default is a seeded group split.")
    cli.add_argument("--theta", type=int, default=64, help="delta threshold in ADXL345 counts")
    cli.add_argument("--epochs", type=int, default=20)
    cli.add_argument("--seed", type=int, default=20261206)
    args = cli.parse_args()
    if args.epochs < 1 or args.theta < 1 or not 0 <= args.seed < 2**32:
        cli.error("use positive epochs and theta, and a uint32 seed")
    try:
        report, weights, golden = benchmark(args)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / "snn_weights.mem").write_text(
            "".join(f"{snn.to_hex_twos(weight, 8)}\n" for weight in weights), encoding="ascii")
        with (args.out_dir / "snn_golden.jsonl").open("w", encoding="utf-8") as stream:
            for row in golden:
                stream.write(json.dumps(row, separators=(",", ":")) + "\n")
        (args.out_dir / "metrics.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Benchmark stopped: {exc}", file=sys.stderr)
        return 1
    print(f"Train sessions: {', '.join(report['train_sessions'])}")
    print(f"Test sessions:  {', '.join(report['test_sessions'])}")
    print(f"{'model':20} {'macro-F1':>8} {'recall':>8} {'precision':>9} {'abstain':>8}")
    for name, metrics in report["models"].items():
        print(f"{name:20} {metrics['macro_f1']:8.3f} {metrics['tamper_recall']:8.3f} "
              f"{metrics['tamper_precision']:9.3f} {metrics['abstentions']:8d}")
    print(f"Report, SNN weights and golden windows saved in {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
