"""fake demo signals and local snn runner"""

import json
import math
from pathlib import Path
from ml import snn
from ml.record import ClipParser, SESSION_PATTERN, store_clip

ROOT = Path(__file__).resolve().parents[2]
BANKS, GOLD = snn.make_windows()


def validate_xyz(xyz, size=128):
    if not isinstance(xyz, list) or len(xyz) != size:
        raise ValueError(f"Expected {size} samples")
    for row in xyz:
        if (
            not isinstance(row, list)
            or len(row) != 3
            or any(type(v) is not int or not -32768 <= v <= 32767 for v in row)
        ):
            raise ValueError("Expected signed 16-bit XYZ")
    return xyz


def fixture(index, golden):
    # build sample xyz waves that match the test masks
    event, slot = divmod(index - 4, 7)
    stimulus = (3, 1, 2, 4)[event % 4]
    if golden:
        kind = (3, 0, 1, 0, 2, 0, 4, 0)[index % 8]
    else:
        # four quiet windows first then one event every seven
        kind = stimulus if slot == 0 else 0
    handling = not golden and stimulus in (3, 2) and slot in (1, 2)
    mask = GOLD[kind]["masks"]
    xyz, row = [], [0, 0, 256]
    for i, bits in enumerate(mask):
        target_xyz = (0, 0, 256)
        if handling:
            # gently tilt a 1g vector out and back
            phase = ((slot - 1) * 128 + i) / 255
            angle = (
                math.radians(16 if stimulus == 3 else -12)
                * math.sin(math.pi * phase) ** 2
            )
            lateral = 256 * math.sin(angle)
            target_xyz = (
                round(0.8 * lateral),
                round(-0.6 * lateral),
                round(256 * math.cos(angle)),
            )
        for axis in range(3):
            direction = (bits >> (2 * axis)) & 3
            target = target_xyz[axis]
            delta = 64 if kind in (1, 2) else (0, 98, -98)[direction]
            if not direction:
                ripple = (
                    0
                    if golden
                    else round(math.sin((128 * index + i) * 0.43 + axis * 2))
                )
                delta = max(-63, min(63, target + ripple - row[axis]))
            row[axis] += delta
        xyz.append(row.copy())
    return xyz, kind


def analyze(xyz, theta=64, weights=BANKS[0]):
    masks = snn.encode_deltas(xyz, theta)
    result = snn.run_snn(masks, weights, return_trace=True)
    rows = [[*v, m, *t["v_out"]] for v, m, t in zip(xyz, masks, result.trace)]
    return rows, dict(
        pred=None if result.abstain else result.pred_class,
        counts=result.counts,
        status=result.status_byte,
        origin="Host SNN",
    )


class Recorder:
    def __init__(self, root=ROOT):
        self.root = root
        self.until = 0
        self.paths = []
        self.rejected = 0
        self.destination = ""
        self.generation = 0
        self.counts = [0] * 4
        self.counted_session = ""
        self.practice = False
        self.last_take = None

    def inventory(self, session, source, practice=False):
        if not SESSION_PATTERN.fullmatch(session):
            raise ValueError("Invalid collection session")
        parent = (
            "workstation/captures/mock"
            if source != "serial"
            else "workstation/captures/practice" if practice else "ml/data/raw"
        )
        directory = self.root / parent / session
        counts = [0] * 4
        if directory.is_symlink() or not directory.resolve().is_relative_to(
            self.root.resolve()
        ):
            raise ValueError("Invalid session directory")
        for path in directory.glob("*.json"):
            clip = json.loads(path.read_text(encoding="utf-8"))
            label = clip.get("label")
            if (
                type(label) is not int
                or label not in range(4)
                or clip.get("session") != session
                or clip.get("sample_rate_hz") != 200
                or clip.get("sw3_source") == "simulated"
                and source == "serial"
            ):
                raise ValueError(f"Check existing clip {path.name}")
            validate_xyz(clip.get("xyz"))
            counts[label] += 1
        self.counts = counts
        self.practice = practice
        self.destination = f"{parent}/{session}"
        self.counted_session = session

    def start(self, session, label, duration, source, now, target=None, practice=False):
        if self.until or source not in ("serial", "mock"):
            raise ValueError("Choose mock or C3 serial and stop any active recording")
        if (
            not SESSION_PATTERN.fullmatch(session)
            or type(label) is not int
            or label not in range(4)
        ):
            raise ValueError("Invalid session or label")
        if type(duration) is not int or not 1 <= duration <= 3600:
            raise ValueError("Duration must be 1-3600 seconds")
        self.inventory(session, source, practice)
        if target is not None and (
            type(target) is not int
            or not 1 <= target <= 999
            or self.counts[label] >= target
        ):
            raise ValueError("Target reached. Change class or increase the target.")
        self.last_take = None

        self.session, self.label = session, label
        self.simulated = source == "mock"
        self.paths, self.rejected = [], 0
        self.generation += 1
        self.until = now + duration

    def save(self, seq, xyz, sw3, override, switches=None):
        directory = self.root / self.destination
        if (
            directory.resolve().parent != directory.parent.resolve()
            or not directory.resolve().is_relative_to(self.root.resolve())
        ):
            raise ValueError("Invalid session directory")
        self.paths.append(
            store_clip(
                directory,
                self.session,
                self.label,
                seq,
                xyz,
                sw3=sw3,
                sw3_override=override,
                sw3_levels=switches,
                simulated=self.simulated,
            )
        )
        self.counts[self.label] += 1

    def discard(self):
        if self.until or not self.paths:
            raise ValueError("Halt first and select a run with a saved clip")
        self.paths[-1].unlink()
        self.paths.pop()
        self.counts[self.label] -= 1
        self.last_take = None


class SerialInput:
    def __init__(self):
        self.parser = ClipParser()
        self.buffer = bytearray()
        self.overflow = False
        self.seen = []

    def feed(self, data, desk=False):
        limit = 1024 if desk else 128
        for byte in data:
            if byte != 10:
                if len(self.buffer) < limit:
                    self.buffer.append(byte)
                else:
                    self.overflow = True
                continue
            line = bytes(self.buffer) if not self.overflow else b"XYZ,"
            self.buffer.clear()
            self.overflow = False
            if not desk:
                clip = self.parser.feed(line)
                if clip:
                    yield clip
                continue
            try:
                msg = json.loads(line)
                if msg["type"] == "samples":
                    yield msg
                elif msg["type"] == "status" and type(msg["desk_armed"]) is bool:
                    yield msg
                elif msg["type"] == "alert" and msg["class_id"] in (2, 3):
                    key = (msg["node_mac"], msg["session"], msg["sequence"])
                    if key not in self.seen:
                        self.seen = self.seen[-63:] + [key]
                        yield msg
            except (KeyError, TypeError, ValueError):
                continue
