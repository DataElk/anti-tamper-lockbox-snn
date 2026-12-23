"""runs windows on the tang fpga and falls back locally if anything fails"""

from contextlib import suppress
from threading import Thread
import json
import time
import numpy as np
from fpga import replay as wire
from ml import snn
from .guided import Guided
from .slide import motion_context, decision
from .handling import MODEL, LABELS, Handling, feat

WEIGHTS = json.loads(MODEL.with_name("tang.json").read_text())["weights"]
PRIMARY = 16
READOUT = MODEL.with_name("readout.npz")
PROBE = [0] + [1 << (i % 6) if i % 5 else 21 for i in range(127)]
PROBE_REF = snn.run_snn(PROBE, WEIGHTS)
PROBE_CYCLES = wire.calc_cycles(PROBE, WEIGHTS)[0]


def inputs(masks, counts):
    # spike trains plus the four lif output counts
    bits = (np.array(masks, dtype=int)[:, None] >> np.arange(6)) & 1
    return [*counts, *feat((bits[:, ::2] - bits[:, 1::2]).astype(float))]


def reference(masks):
    r = snn.run_snn(masks, WEIGHTS)
    return r.counts, r.status_byte, 0


def find_device():
    from serial.tools import list_ports

    matches = [
        p.device
        for p in list_ports.comports()
        if (p.vid, p.pid, p.serial_number) == (0x0403, 0x6010, "FACTORYAIOT_PRO")
    ]
    return matches[0] if len(matches) == 1 else None


class Tang:
    def __init__(self, hybrid=True, pc=False):
        self.gate = Guided()
        self.readout = Handling(READOUT) if hybrid else None
        self.fallback = Handling()
        self.pc = pc
        self.port = None
        self.next_check = 0
        self.message = ""
        self.verified_windows = 0
        self.cycles = None
        self.rtt = None

    def state(self):
        return dict(
            verified=self.port is not None and self.verified_windows > 0,
            port=getattr(self.port, "port", None),
            hybrid=self.readout is not None,
            pcOnly=self.pc,
            reason=self.message,
            cycles=self.cycles,
            rtt=self.rtt,
            theta=PRIMARY,
            windows=self.verified_windows,
        )

    def select_pc(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("Expected a Boolean PC selection")
        self.pc = enabled
        self.gate.interrupt("")
        self.close()
        self.next_check = 0
        self.message = ""
        if not enabled:
            self.check()

    def close(self):
        if self.port:
            with suppress(OSError):
                self.port.close()
        self.port = None
        self.verified_windows = 0
        self.cycles = self.rtt = None

    def exchange(self, packet):
        if self.port.write(packet) != len(packet):
            raise OSError("Short Tang write")
        return wire.read_exact(self.port, 12)

    def run(self, masks):
        start = time.perf_counter()
        counts, status, cycles = wire.parse_infer(
            self.exchange(snn.pack_infer_req(masks))
        )
        ms = (time.perf_counter() - start) * 1000
        if (
            not (status & 64)
            or status & 128
            or max(counts) > 128
            or not 2900 <= cycles <= 25000
        ):
            raise ValueError("Invalid Tang result")
        best = max(counts)
        tied = counts.count(best) > 1 and best > 0
        abstain = not best or tied
        pred = counts.index(best)
        expected = (
            64
            | pred
            | (4 if abstain else 0)
            | (8 if not best else 0)
            | (16 if tied else 0)
            | (32 if not abstain and pred >= 2 else 0)
        )
        if expected != status:
            raise ValueError("Tang status/count mismatch")
        return counts, status, cycles, ms

    def check(self):
        if self.pc or time.monotonic() < self.next_check:
            return
        self.next_check = time.monotonic() + 3
        try:
            if self.port is None:
                import serial

                name = find_device()
                if not name:
                    self.message = "Tang unavailable"
                    return
                self.port = serial.Serial(name, 115200, timeout=0.11, write_timeout=0.1)
                self.port.reset_input_buffer()
                # ping the board before uploading weights
                wire.parse_telem(self.exchange(wire.pack_telem_req()))
                if (
                    wire.parse_weight_ack(
                        self.exchange(wire.pack_weight_req(WEIGHTS))
                    )
                    != 64
                ):
                    raise ValueError("Weight upload failed")
            if self.run(PROBE)[:3] != (
                PROBE_REF.counts,
                PROBE_REF.status_byte,
                PROBE_CYCLES,
            ):
                raise ValueError("Tang self-test mismatch")
            self.message = ""
        except (ValueError, OSError) as exc:
            self.failed(exc)

    def failed(self, exc):
        # close on a daemon thread so windows usb hangs dont freeze the loop
        port, self.port = self.port, None
        if port:

            def release():
                with suppress(OSError):
                    port.close()

            Thread(target=release, daemon=True).start()
        self.close()
        self.message = str(exc)
        self.next_check = time.monotonic() + 4

    def preview(self, xyz, trace):
        # check each live window matches our python ref
        if not self.port:
            return
        try:
            counts, status, cycles, ms = self.run(snn.encode_deltas(xyz, PRIMARY))
            if tuple(trace["counts"]) != counts or trace["status"] != status:
                raise ValueError("Live FPGA / trace mismatch")
            self.cycles = cycles
            self.rtt = round(ms, 2)
            self.verified_windows += 1
        except (ValueError, OSError) as exc:
            self.failed(exc)

    def classify(self, xyz):
        rasters = [
            snn.encode_deltas(xyz, t)
            for t in ((8, PRIMARY) if self.readout else (PRIMARY,))
        ]
        replies = []
        if self.port:
            try:
                replies = [self.run(m) for m in rasters]
            except (ValueError, OSError) as exc:
                self.failed(exc)
        if not self.port:
            label = int(self.fallback.scores(xyz).argmax())
            return dict(
                pred=label,
                name=LABELS[label],
                attack=label in (2, 3),
                origin="Extra Trees",
                classifier="Extra Trees",
                direct=None,
                counts=[],
                status=0,
                cycles=None,
                rtt=None,
                passes=[],
            )
        counts, status, _ = replies[-1][:3]
        origin = "SNN"
        direct = None if status & 4 else status & 3
        pred = direct
        if self.readout:
            features = [v for m, r in zip(rasters, replies) for v in inputs(m, r[0])]
            features.extend(motion_context(xyz))
            pred = decision(self.readout.feature_scores(features))
        return dict(
            pred=pred,
            name=LABELS[pred] if pred is not None else "Abstain",
            attack=pred in (2, 3),
            origin=origin,
            classifier="Extra Trees" if self.readout else "SNN",
            direct=direct,
            counts=counts,
            status=status,
            cycles=sum(r[2] for r in replies),
            rtt=round(sum(r[3] for r in replies), 2),
            passes=[(r[0], r[1], r[2]) for r in replies],
        )

    def feed(self, first, rows):
        for i, row in enumerate(rows):
            take = self.gate.feed(first + i, row[:3], 0, 0)
            if take:
                return self.classify(take.xyz)
