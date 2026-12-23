"""saves labeled 200 hz clips from serial or a file"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from .snn import INT16_MAX, INT16_MIN, T_WINDOW
else:
    from snn import INT16_MAX, INT16_MIN, T_WINDOW

CLASS_NAMES = ("BENIGN_KNOCK", "BENIGN_SLIDE", "TAMPER_PRY", "TAMPER_SAW")
SCHEMA_VERSION = 1
SAMPLE_RATE_HZ = 200
SAMPLE_UNITS = "adxl345_lsb"
MAX_LINE_BYTES = 128
SESSION_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


class ClipParser:
    """parses one clip between clip and end lines"""

    def __init__(self):
        self.sequence = None
        self.samples = []
        self.discarded = 0
        self.sw3 = None

    def discard(self):
        if self.sequence is not None:
            self.discarded += 1
        self.sequence = None
        self.samples = []
        self.sw3 = None

    def feed(self, line):
        kind, _, fields = line.strip().partition(b",")
        if kind not in (b"CLIP", b"XYZ", b"SW3", b"END"):
            return None
        if kind == b"CLIP":
            self.discard()
        elif self.sequence is None:
            return None
        try:
            values = tuple(int(field) for field in fields.split(b","))
            if kind == b"CLIP":
                sequence, rate, size = values
                if not 0 <= sequence <= 0xFFFFFFFF or (rate, size) != (SAMPLE_RATE_HZ, T_WINDOW):
                    raise ValueError("invalid clip header")
                self.sequence = sequence
            elif kind == b"SW3":
                # raw switch state tied to this clip id
                sequence, level = values
                if sequence != self.sequence or level not in (0, 1) or self.sw3 is not None:
                    raise ValueError("invalid SW3 snapshot")
                self.sw3 = level
            elif kind == b"XYZ":
                sequence, index, x, y, z = values
                if sequence != self.sequence or index != len(self.samples) or index >= T_WINDOW:
                    raise ValueError("sample counter gap or duplicate")
                if not all(INT16_MIN <= value <= INT16_MAX for value in (x, y, z)):
                    raise ValueError("sample out of int16 range")
                self.samples.append((x, y, z))
            else:
                (sequence,) = values
                if sequence != self.sequence or len(self.samples) != T_WINDOW:
                    raise ValueError("incorrect clip end")
                samples = self.samples
                self.sequence, self.samples = None, []
                return sequence, samples
        except ValueError:
            if kind == b"CLIP":
                self.discarded += 1
            self.discard()
        return None


def stream_lines(stream, follow):
    """keeps partial lines across timeouts and caps line length"""
    pending = bytearray()
    overlong = False
    while True:
        chunk = stream.readline(MAX_LINE_BYTES + 1)
        if not chunk and not follow:
            return
        if not overlong:
            pending.extend(chunk)
            if len(pending) > MAX_LINE_BYTES:
                pending.clear()
                overlong = True
        if chunk.endswith(b"\n"):
            yield b"XYZ," if overlong else bytes(pending)
            pending.clear()
            overlong = False
        elif follow:
            yield None


def store_clip(directory, session, label, sequence, samples, *,
               sw3=None, sw3_override=False, simulated=False, sw3_levels=None):
    clip_id = uuid.uuid4().hex
    payload = {
        "schema_version": SCHEMA_VERSION,
        "session": session,
        "clip_id": clip_id,
        "capture_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "source_sequence": sequence,
        "sample_rate_hz": SAMPLE_RATE_HZ,
        "sample_units": SAMPLE_UNITS,
        "label": label,
        "xyz": samples,
        "sw3": sw3,
        "sw3_source": "simulated" if simulated else "physical" if sw3 is not None else "unknown",
        "sw3_override": sw3_override,
    }
    if sw3_levels is not None:
        if (len(sw3_levels) != T_WINDOW or sw3_levels[-1] != sw3
                or any(level not in (0, 1) for level in sw3_levels)):
            raise ValueError("Invalid per-tick SW3 levels")
        payload["sw3_levels"] = sw3_levels
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{clip_id}.json"
    temp = path.with_suffix(".tmp")
    try:
        with temp.open("x", encoding="utf-8") as file:
            json.dump(payload, file, separators=(",", ":"))
            file.write("\n")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def record(stream, args, follow):
    parser = ClipParser()
    directory = args.out_dir / args.session
    completed = 0
    deadline = time.monotonic() + args.idle_timeout
    try:
        for line in stream_lines(stream, follow):
            if follow and time.monotonic() >= deadline:
                raise TimeoutError(f"no complete clip in {args.idle_timeout:g} seconds")
            clip = parser.feed(line) if line is not None else None
            if clip is not None:
                path = store_clip(directory, args.session, args.label, *clip, sw3=parser.sw3)
                print(path, flush=True)
                completed += 1
                if completed == args.clips:
                    break
                deadline = time.monotonic() + args.idle_timeout
    finally:
        parser.discard()
        print(f"Saved {completed} clip(s). Discarded {parser.discarded} incomplete or invalid frame(s).",
              file=sys.stderr)
    if completed != args.clips:
        raise ValueError(f"requested {args.clips} clips and received {completed}")


def label_id(text):
    labels = {name: i for i, name in enumerate(CLASS_NAMES)}
    labels.update({str(i): i for i in range(len(CLASS_NAMES))})
    try:
        return labels[text.upper()]
    except KeyError:
        raise argparse.ArgumentTypeError(f"use 0-3 or one of {', '.join(CLASS_NAMES)}") from None


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--port", help="USB serial port, e.g. COM5")
    source.add_argument("--replay", type=Path, help="read a saved node Serial stream")
    cli.add_argument("--session", required=True, type=str.lower, help="shared ID for one collection session")
    cli.add_argument("--label", required=True, type=label_id, help="class ID or name for these captures")
    cli.add_argument("--clips", type=int, default=1)
    cli.add_argument("--out-dir", type=Path, default=Path("ml/data/raw"))
    cli.add_argument("--idle-timeout", type=float, default=60, help="seconds between complete Serial clips")
    args = cli.parse_args()
    if not SESSION_PATTERN.fullmatch(args.session):
        cli.error("session must contain 1-64 letters, digits, underscores or hyphens and start with a letter or digit")
    if args.clips < 1 or not 0 < args.idle_timeout < float("inf"):
        cli.error("clips and idle-timeout must be positive and finite")
    try:
        if args.replay is not None:
            with args.replay.open("rb") as stream:
                record(stream, args, follow=False)
        else:
            try:
                import serial
            except ImportError:
                cli.error("install pyserial to use --port")
            with serial.serial_for_url(args.port, baudrate=115200, timeout=0.2) as stream:
                record(stream, args, follow=True)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as exc:
        print(f"Capture stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
