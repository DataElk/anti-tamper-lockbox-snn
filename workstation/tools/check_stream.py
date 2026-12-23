"""quick read only check on the s3 serial stream"""

import argparse
import math
import statistics
import time
from pathlib import Path

from serial import Serial
from workstation.bridge.app import DESK_BAUD
from workstation.bridge.live import UINT32, validate
from workstation.bridge.signals import SerialInput


def inspect(stream, duration, replay=False):
    parser = SerialInput()
    start = time.monotonic()
    total = count = errors = gaps = restarts = edges = triggers = alerts = 0
    first = previous = status = initial_status = None
    xyz = []
    while replay or time.monotonic() - start < duration:
        data = stream.read(4096 if replay else min(stream.in_waiting or 1, 4096))
        if not data and replay:
            break
        total += len(data)
        for msg in parser.feed(data, True):
            if msg["type"] == "status":
                status = msg
                if initial_status is None:
                    initial_status = status
                continue
            if msg["type"] == "alert":
                alerts += 1
                continue
            try:
                validate(msg)
            except ValueError:
                errors += 1
                continue
            if previous is not None:
                if msg["sid"] != previous["sid"]:
                    restarts += 1
                elif ((msg["seq"] - previous["seq"]) & UINT32) != 10:
                    gaps += 1
            first = first or msg
            previous = msg
            count += 1
            edges += msg["edges"].bit_count()
            triggers += msg["activity"].bit_count()
            if len(xyz) < 400:
                xyz.extend(msg["xyz"])
    elapsed = time.monotonic() - start
    if not replay:
        print(
            f"USB {total} bytes in {elapsed:.3f} s, {total/elapsed:.1f} B/s, {100*(1-total/elapsed/(DESK_BAUD/10)):.2f}% 8N1 budget free"
        )
    print(
        f"{count} packets / {10*count} samples, {errors} invalid, {gaps} discontinuities, {restarts} session changes"
    )
    print(f"SW3 transitions {edges}, INT1 ticks {triggers}, alerts {alerts}")
    if count < 2:
        raise SystemExit(
            "No usable stream. Check node profile, channel, desk MAC and USB port."
        )
    ms = (previous["ts"] - first["ts"]) & UINT32
    rate = 10000 * (count - 1) / ms if ms else 0
    print(
        f"Delivered rate from node timestamps {rate:.3f} Hz, last SW3 {previous['sw3']}, RSSI {previous['rssi']} dBm"
    )
    means = [statistics.mean(axis) for axis in zip(*xyz)]
    print(
        f"First {len(xyz)} samples mean counts {means}, vector length {math.hypot(*means)*.0039:.4f} g nominal"
    )
    bad = bool(errors or gaps or restarts or abs(rate - 200) > 5)
    if status:
        print(
            f"Desk {status['desk_mac']} channel {status['channel']}, rx_pkts {status['rx_pkts']}"
        )
        bad |= (
            status["channel"] != 1
            or status["desk_mac"].upper() != "30:ED:A0:A8:37:D4"
            or not status["desk_armed"]
        )
        for key in (
            "seq_gaps",
            "queue_drops",
            "bad_frames",
            "rx_drops",
            "report_drops",
            "ack_errors",
        ):
            delta = (status[key] - initial_status[key]) & UINT32
            print(f"{key} +{delta}")
            bad |= bool(delta)
    elif not replay:
        raise SystemExit("No S3 status received")
    if bad:
        raise SystemExit("Check pairing, timing and loss counters.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--port")
    source.add_argument("--replay", type=Path)
    cli.add_argument("--seconds", type=float, default=10)
    args = cli.parse_args()
    if args.replay:
        with args.replay.open("rb") as file:
            inspect(file, 0, True)
    else:
        with Serial(args.port, DESK_BAUD, timeout=0.1) as port:
            time.sleep(1)
            port.reset_input_buffer()
            inspect(port, args.seconds)


if __name__ == "__main__":
    main()
