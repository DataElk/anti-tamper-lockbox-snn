"""stitches c3 batches together and drops windows on any gap"""

from dataclasses import dataclass

from .signals import analyze, validate_xyz

UINT32 = 0xFFFFFFFF
BATCH = 10
WINDOW = 128
MASK = (1 << BATCH) - 1


def integer(frame, name, maximum=UINT32):
    value = frame.get(name)
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f"Bad samples field {name}")
    return value


def validate(frame):
    if integer(frame, "v") != 1:
        raise ValueError("Unsupported samples version")
    for field in ("sid", "seq", "ts", "drops"):
        integer(frame, field)
    if type(frame.get("rssi")) is not int or not -128 <= frame["rssi"] <= 127:
        raise ValueError("Invalid RSSI")
    levels = integer(frame, "levels", MASK)
    edges = integer(frame, "edges", MASK)
    activity = integer(frame, "activity", MASK)
    if (
        integer(frame, "sw3") != levels >> (BATCH - 1)
        or integer(frame, "edge") != int(bool(edges))
        or integer(frame, "int1") != int(bool(activity))
        or (edges ^ levels ^ (levels << 1)) & (MASK & ~1)
    ):
        raise ValueError("Inconsistent switch or INT1 masks")
    validate_xyz(frame.get("xyz"), BATCH)


@dataclass
class Segment:
    rows: list
    levels: list
    activity: list
    boundary: bool
    seq: int
    row_seq: int
    result: dict | None = None
    xyz: list | None = None
    switches: list | None = None


class LiveStream:
    def __init__(self, trace_config=()):
        self.trace_config = trace_config
        self.last = None
        self.xyz = []
        self.switches = []
        self.first = 0
        self.dropped = 0
        self.counters = {}

    def interrupt(self):
        if self.xyz:
            self.dropped += 1
        self.xyz = []
        self.switches = []
        self.last = None

    def status(self, frame):
        # status can arrive late so drop partial windows if counters jump
        for key in ("queue_drops", "seq_gaps", "bad_frames"):
            value = frame.get(key)
            if type(value) is int:
                if value != self.counters.get(key, value):
                    self.interrupt()
                self.counters[key] = value

    def push(self, frame):
        try:
            validate(frame)
        except ValueError:
            self.interrupt()
            raise
        old = self.last
        if old and frame["sid"] == old["sid"]:
            step = (frame["seq"] - old["seq"]) & UINT32
            if step == 0 or step >= 1 << 31:
                # skip duplicate or late packets
                return
            elapsed = (frame["ts"] - old["ts"]) & UINT32
            if (
                step != BATCH
                or frame["drops"] != old["drops"]
                or not 20 <= elapsed <= 80
                or (old["sw3"] ^ (frame["levels"] & 1)) != (frame["edges"] & 1)
            ):
                self.interrupt()
        elif old:
            self.interrupt()

        boundary = self.last is None
        self.last = frame
        offset = 0
        while offset < BATCH:
            start = len(self.xyz)
            if not start:
                self.first = (frame["seq"] + offset) & UINT32
            end = min(BATCH, offset + WINDOW - start)
            levels = [(frame["levels"] >> i) & 1 for i in range(offset, end)]
            activity = [(frame["activity"] >> i) & 1 for i in range(offset, end)]
            self.xyz.extend(frame["xyz"][offset:end])
            self.switches.extend(levels)
            # only emit real arrived ticks and classify once we hit 128
            rows, result = analyze(
                self.xyz + [self.xyz[-1]] * (WINDOW - len(self.xyz)), *self.trace_config
            )
            segment = Segment(
                rows[start : len(self.xyz)],
                levels,
                activity,
                boundary,
                self.first,
                (frame["seq"] + offset) & UINT32,
            )
            if len(self.xyz) == WINDOW:
                segment.result, segment.xyz, segment.switches = (
                    result,
                    self.xyz,
                    self.switches,
                )
                self.xyz, self.switches = [], []
            yield segment
            offset = end
            boundary = False
