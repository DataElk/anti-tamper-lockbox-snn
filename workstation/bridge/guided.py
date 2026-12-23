"""grabs one motion event at a time before any display flip"""

from collections import deque
from dataclasses import dataclass
from statistics import mean

HZ = 200
PRE = 8
WINDOW = 128
QUIET = 150
ONSET = 20 # roughly 78 mg per axis from rest
MASK32 = 0xFFFFFFFF


def distance(a, b):
    return max(abs(x - y) for x, y in zip(a, b))


@dataclass
class Take:
    first: int
    xyz: list
    switches: list
    int1: list

    def summary(self):
        steps = [distance(a, b) for a, b in zip(self.xyz, self.xyz[1:])]
        return dict(
            peak=max(steps),
            spikes=sum(v >= 64 for v in steps),
            int1=sum(self.int1),
            trace=steps,
            first=self.first,
        )


class Guided:
    def __init__(self):
        self.history = deque(maxlen=QUIET)
        self.take = None
        self.anchor = None
        self.cooldown = 0
        self.reason = ""
        self.pending = False

    @property
    def phase(self):
        if self.take:
            return "capturing"
        if self.cooldown:
            return "saved"
        return "ready" if self.anchor is not None else "settling"

    def interrupt(self, reason):
        lost = self.take is not None
        self.history.clear()
        self.anchor = None
        self.take = None
        self.pending = False
        self.cooldown = 0
        self.reason = reason
        return lost

    def feed(self, seq, xyz, level, activity):
        if self.cooldown:
            self.cooldown -= 1
            return
        if self.take:
            self.take.xyz.append(xyz)
            self.take.switches.append(level)
            self.take.int1.append(activity)
            if len(self.take.xyz) == WINDOW:
                clip = self.take
                self.interrupt("")
                self.cooldown = HZ // 2
                return clip
            return
        if self.anchor is None:
            self.history.append((xyz, level, activity))
            if len(self.history) == QUIET:
                axes = list(zip(*(row for row, _, _ in self.history)))
                # make sure the box sits still long enough to set a baseline
                center = tuple(mean(axis) for axis in axes)
                excursions = [distance(row, center) for row, _, _ in self.history]
                if max(excursions) < ONSET and sum(d > 10 for d in excursions) <= 6:
                    self.anchor = center
                    self.reason = ""
            return

        # int1 can blip on radio noise so trigger on real motion instead
        excursion = distance(xyz, self.anchor)
        if excursion >= 32 or (self.pending and excursion >= ONSET):
            lead = int(self.pending)
            part = list(self.history)[-(PRE + lead) :] + [(xyz, level, activity)]
            self.take = Take(
                (seq - PRE - lead) & MASK32,
                [p[0] for p in part],
                [p[1] for p in part],
                [p[2] for p in part],
            )
            return
        self.pending = excursion >= ONSET
        self.history.append((xyz, level, activity))
