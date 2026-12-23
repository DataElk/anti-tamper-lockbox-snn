"""saves a jsonl log while recording a take"""
import json
import os
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4


class Take:
    def __init__(self, folder=None):
        self.folder = folder or Path(__file__).resolve().parents[1] / "takes"
        self.file = None
        self.pending = []
        self.lost = 0
        self.start = 0

    def note(self, kind, value):
        if self.file:
            if len(self.pending) >= 4096:
                self.lost += 1
                return
            self.pending.append(dict(server_us=(time.monotonic_ns()-self.start)//1000,
                                     kind=kind, value=value))

    def begin(self, wall):
        if self.file:
            raise ValueError("Already filming")
        self.folder.mkdir(parents=True, exist_ok=True)
        name = datetime.now().strftime("take-%Y%m%d-%H%M%S-") + uuid4().hex[:8]
        self.file = (self.folder / (name + ".jsonl")).open("x", encoding="utf-8")
        self.start = time.monotonic_ns()
        self.lost = 0
        self.write([dict(format="lockbox-take-1", wall=wall, hz=200)])
        return self.file.name

    def write(self, records):
        # disk writes happen on a worker thread
        self.file.writelines(json.dumps(r, separators=(",", ":"), allow_nan=False)
                             + "\n" for r in records)
        self.file.flush()

    def finish(self, complete):
        if not self.file:
            return None
        f = self.file
        try:
            self.write(self.pending + [dict(complete=complete, lost=self.lost)])
            os.fsync(f.fileno())
            return Path(f.name).name
        finally:
            self.file = None
            self.pending = []
            f.close()
