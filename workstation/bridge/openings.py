"""records normal opening clips separately from training data"""

import json
import uuid
from datetime import datetime, timezone

STYLES = ("careful", "normal", "quick", "fumble", "reposition")
HZ = 200
COUNTDOWN = 3 * HZ
SAMPLES = 8 * HZ
GOAL = 20


class Openings:
    def __init__(self):
        self.counts = [0] * len(STYLES)
        self.last = None
        self.style = None
        self.reason = ""
        self.phase = "idle"
        self.elapsed = 0

    def inventory(self, root):
        self.folder = root / "workstation/captures/openings"
        if not self.folder.resolve().is_relative_to(root.resolve()):
            raise ValueError("Invalid opening directory")
        self.counts = [
            sum(1 for p in self.folder.glob(f"{style}-*.json")) for style in STYLES
        ]
        if self.last and not self.last.is_file():
            self.last = None

    def state(self):
        return dict(
            counts=self.counts,
            style=self.style,
            phase=self.phase,
            reason=self.reason,
            elapsed=self.elapsed,
            undo=self.last.name.split("-")[0] if self.last else None,
        )

    def start(self, root, style, override):
        self.inventory(root)
        if style not in STYLES or self.counts[STYLES.index(style)] >= GOAL:
            raise ValueError("Choose an unfinished opening style")
        self.style = style
        self.override = override
        self.phase = "settling"
        self.reason = ""
        self.elapsed = 0
        self.xyz, self.levels, self.activity = [], [], []

    def interrupt(self, reason):
        if self.phase not in ("settling", "capturing"):
            return False
        self.phase = "idle"
        self.reason = reason or "Canceled · no file saved"
        self.elapsed = 0
        self.xyz, self.levels, self.activity = [], [], []
        return True

    def feed(self, seq, row, level, flag):
        if self.elapsed == COUNTDOWN:
            self.first = seq & 0xFFFFFFFF
        if self.elapsed >= COUNTDOWN:
            if (seq - self.first - len(self.xyz)) & 0xFFFFFFFF:
                raise ValueError("Opening interrupted by missing samples")
            self.xyz.append(row[:3])
            self.levels.append(level)
            self.activity.append(flag)
        self.elapsed += 1
        if self.elapsed == COUNTDOWN:
            self.phase = "capturing"
        return len(self.xyz) == SAMPLES

    def save(self):
        if len(self.xyz) != SAMPLES or self.phase != "capturing":
            raise ValueError("Incomplete opening")
        uid = uuid.uuid4().hex
        doc = dict(
            schema="lockbox.opening.v1",
            style=self.style,
            clip_id=uid,
            capture_utc=datetime.now(timezone.utc).isoformat(),
            source_sequence=self.first,
            sample_rate_hz=HZ,
            sample_units="adxl345_lsb",
            xyz=self.xyz,
            sw3_levels=self.levels,
            sw3_override=self.override,
            int1=self.activity,
        )
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{self.style}-{uid}.json"
        tmp = path.with_suffix(".tmp")
        try:
            with tmp.open("x", encoding="utf8") as f:
                json.dump(doc, f, separators=(",", ":"))
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
        self.counts[STYLES.index(self.style)] += 1
        self.last = path
        self.phase = "saved"
        self.reason = "Saved · re-lock before the next take"

    def discard(self, style):
        if (
            not self.last
            or style not in STYLES
            or not self.last.name.startswith(style + "-")
        ):
            raise ValueError("No matching opening to discard")
        self.last.unlink()
        self.last = None
        self.counts[STYLES.index(style)] -= 1
        self.phase = "idle"
        self.elapsed = 0
        self.reason = "Last opening discarded"
