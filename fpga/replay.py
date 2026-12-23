#!/usr/bin/env python3
"""sends test windows to the tang nano 9k over uart and times it"""

from __future__ import annotations

import argparse
import csv
import struct
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "ml"))

import snn

FPGA_CLK_HZ = 27_000_000.0
DENSE_MACS = 128 * 160

CMD_INFER = 0x55
CMD_TELEM = 0x56
CMD_WEIGHTS = 0x57


def calc_cycles(masks: Sequence[int], weights: Sequence[int]) -> Tuple[int, int]:
    """count cycles and synapse adds the fpga core should take"""
    res = snn.run_snn(masks, weights, return_trace=True)
    assert res.trace is not None

    cycles = 0
    synapse_adds = 0
    for tick_info in res.trace:
        mask = int(tick_info["mask"]) & 0x3F
        hid_spikes: Tuple[int, ...] = tick_info["hid_spikes"]
        h_mask = 0
        for idx, spk in enumerate(hid_spikes):
            if spk:
                h_mask |= 1 << idx

        cycles += 1

        i = 0
        while i < 6 and (mask >> i) != 0:
            if ((mask >> i) & 1) == 0:
                cycles += 1
            else:
                # scan plus pipe fill plus 16 hidden adds
                cycles += 18
                synapse_adds += 16
            i += 1
        if i < 6:
            cycles += 1

        cycles += 16

        h = 0
        while h < 16 and (h_mask >> h) != 0:
            if ((h_mask >> h) & 1) == 0:
                cycles += 1
            else:
                # scan plus pipe fill plus 4 output adds
                cycles += 6
                synapse_adds += 4
            h += 1
        if h < 16:
            cycles += 1

        cycles += 4

    cycles += 1
    return cycles, synapse_adds


def pack_telem_req() -> bytes:
    body = bytes([snn.UART_SYNC_0, CMD_TELEM])
    return body + bytes([snn.xor_checksum(body)])


def pack_weight_req(weights: Sequence[int]) -> bytes:
    if len(weights) != snn.N_WEIGHTS:
        raise ValueError(f"Expected {snn.N_WEIGHTS} weights, got {len(weights)}")
    w_bytes = bytes([int(w) & 0xFF for w in weights])
    body = bytes([snn.UART_SYNC_0, CMD_WEIGHTS]) + w_bytes
    return body + bytes([snn.xor_checksum(body)])


def parse_infer(frame: bytes) -> Tuple[Tuple[int, int, int, int], int, int]:
    if len(frame) != 12:
        raise ValueError(f"Short/invalid inference reply length: {len(frame)} != 12")
    if frame[0] != snn.UART_SYNC_0 or frame[1] != CMD_INFER:
        raise ValueError(f"Bad inference reply sync header: {frame[:2].hex()}")
    if snn.xor_checksum(frame[:11]) != frame[11]:
        raise ValueError(f"Inference reply XOR checksum mismatch: {frame.hex()}")
    counts = (frame[2], frame[3], frame[4], frame[5])
    status = frame[6]
    (cycles,) = struct.unpack("<I", frame[7:11])
    return counts, status, cycles


def parse_telem(frame: bytes) -> Tuple[int, int, int]:
    if len(frame) != 12:
        raise ValueError(f"Short/invalid telemetry reply length: {len(frame)} != 12")
    if frame[0] != snn.UART_SYNC_0 or frame[1] != CMD_TELEM:
        raise ValueError(f"Bad telemetry reply sync header: {frame[:2].hex()}")
    if snn.xor_checksum(frame[:11]) != frame[11]:
        raise ValueError(f"Telemetry reply XOR checksum mismatch: {frame.hex()}")
    cycles, synapse_adds = struct.unpack("<II", frame[2:10])
    status = frame[10]
    return cycles, synapse_adds, status


def parse_weight_ack(frame: bytes) -> int:
    if len(frame) != 12:
        raise ValueError(f"Short/invalid weight ACK length: {len(frame)} != 12")
    if frame[0] != snn.UART_SYNC_0 or frame[1] != CMD_WEIGHTS:
        raise ValueError(f"Bad weight ACK sync header: {frame[:2].hex()}")
    if snn.xor_checksum(frame[:11]) != frame[11]:
        raise ValueError(f"Weight ACK XOR checksum mismatch: {frame.hex()}")
    return frame[6]


class FakeTang:
    """fake fpga serial port so self test works without hardware"""

    def __init__(self, init_weights: Sequence[int], baud: int = 115_200) -> None:
        self.weights: List[int] = list(init_weights)
        self.baud = baud
        self.last_cycles = 0
        self.last_synapse_adds = 0
        self.last_status = 0
        self._rx_buf = bytearray()
        self._tx_buf = bytearray()

    def reset_input_buffer(self) -> None:
        self._tx_buf.clear()

    def write(self, data: bytes) -> int:
        self._rx_buf.extend(data)
        self._process()
        return len(data)

    def read(self, size: int) -> bytes:
        out = bytes(self._tx_buf[:size])
        del self._tx_buf[:size]
        return out

    def close(self) -> None:
        pass

    def _emit_reply(self, cmd: int, payload9: bytes) -> None:
        assert len(payload9) == 9
        body = bytes([snn.UART_SYNC_0, cmd]) + payload9
        self._tx_buf.extend(body + bytes([snn.xor_checksum(body)]))

    def _process(self) -> None:
        while len(self._rx_buf) >= 3:
            if self._rx_buf[0] != snn.UART_SYNC_0:
                del self._rx_buf[0]
                continue
            cmd = self._rx_buf[1]
            if cmd == snn.UART_SYNC_0:
                del self._rx_buf[0]
                continue
            if cmd == CMD_INFER:
                req_len = 131
            elif cmd == CMD_TELEM:
                req_len = 3
            elif cmd == CMD_WEIGHTS:
                req_len = 163
            else:
                del self._rx_buf[:2]
                continue

            if len(self._rx_buf) < req_len:
                return

            pkt = bytes(self._rx_buf[:req_len])
            del self._rx_buf[:req_len]

            if snn.xor_checksum(pkt[:-1]) != pkt[-1]:
                self.last_status = 0x80
                self._emit_reply(cmd, bytes([0, 0, 0, 0, 0x80, 0, 0, 0, 0]))
                continue

            if cmd == CMD_INFER:
                masks = list(pkt[2:130])
                res = snn.run_snn(masks, self.weights)
                cyc, adds = calc_cycles(masks, self.weights)
                self.last_cycles = cyc
                self.last_synapse_adds = adds
                self.last_status = res.status_byte
                payload = bytes(list(res.counts) + [res.status_byte]) + struct.pack("<I", cyc)
                self._emit_reply(CMD_INFER, payload)
            elif cmd == CMD_TELEM:
                payload = struct.pack("<II", self.last_cycles, self.last_synapse_adds) + bytes([self.last_status])
                self._emit_reply(CMD_TELEM, payload)
            elif cmd == CMD_WEIGHTS:
                self.weights = [
                    (b - 256 if b >= 128 else b) for b in pkt[2:162]
                ]
                self._emit_reply(CMD_WEIGHTS, bytes([160, 0, 0, 0, 0x40, 0, 0, 0, 0]))


def read_exact(port_obj: object, n_bytes: int) -> bytes:
    buf = bytearray()
    while len(buf) < n_bytes:
        chunk = port_obj.read(n_bytes - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def list_ports() -> List[str]:
    try:
        from serial.tools import list_ports
        return [f"{p.device} ({p.description})" for p in list_ports.comports()]
    except Exception:
        return []


def run_replay(
    port_obj: object,
    bank0_only: bool = False,
    query_telem: bool = True,
    repeats: int = 1,
    csv_out: Optional[Path] = None,
    baud: int = 115_200,
) -> int:
    banks, records = snn.make_windows()
    if bank0_only:
        records = [r for r in records if int(r["bank_id"]) == 0]

    active_bank = 0
    mismatches = 0
    rows: List[Dict[str, object]] = []

    wire_tx_rx_ms = ((131 + 12) * 10.0 * 1000.0) / float(baud)

    print("=" * 112)
    print(
        f"Tang Nano 9K Golden-Raster Replay | Windows: {len(records)} x {repeats} | "
        f"115200 8N1 Theoretical Wire Time (131B+12B): {wire_tx_rx_ms:.2f} ms"
    )
    print("=" * 112)
    print(
        f"{'ID':>2}  {'Window Name':<26} {'MCU/Ref Counts':<17} {'FPGA Counts':<17} "
        f"{'St':>4} {'Match':>5}  {'Cycles':>6} {'Core(ms)':>8} {'SynAdds':>7} {'Skip%':>6} {'RTT(ms)':>8}"
    )
    print("-" * 112)

    for rec in records:
        win_id = int(rec["id"])
        name = str(rec["name"])
        bank_id = int(rec["bank_id"])
        masks: List[int] = list(rec["masks"])

        ref_res = snn.run_snn(masks, banks[bank_id])
        exp_cycles, exp_adds = calc_cycles(masks, banks[bank_id])

        # upload new weight bank before timing the inference call
        if bank_id != active_bank:
            port_obj.reset_input_buffer()
            w_pkt = pack_weight_req(banks[bank_id])
            port_obj.write(w_pkt)
            ack_st = parse_weight_ack(read_exact(port_obj, 12))
            if ack_st != 0x40:
                raise RuntimeError(f"Weight bank {bank_id} load failed with status 0x{ack_st:02X}")
            active_bank = bank_id

        req_pkt = snn.pack_infer_req(masks)
        rtts_ms: List[float] = []
        fpga_counts = (0, 0, 0, 0)
        fpga_status = 0
        fpga_cycles = 0

        for _ in range(max(1, repeats)):
            port_obj.reset_input_buffer()
            t0 = time.perf_counter()
            port_obj.write(req_pkt)
            reply_raw = read_exact(port_obj, 12)
            t1 = time.perf_counter()
            rtts_ms.append((t1 - t0) * 1000.0)
            fpga_counts, fpga_status, fpga_cycles = parse_infer(reply_raw)

        # grab synapse adds after stopping the rtt timer
        if query_telem:
            port_obj.write(pack_telem_req())
            telem_cycles, fpga_adds, _ = parse_telem(read_exact(port_obj, 12))
            telem_ok = (telem_cycles == fpga_cycles) and (fpga_adds == exp_adds)
        else:
            fpga_adds = exp_adds
            telem_ok = True

        is_match = (
            (fpga_counts == ref_res.counts)
            and (fpga_status == ref_res.status_byte)
            and (fpga_cycles == exp_cycles)
            and telem_ok
        )
        if not is_match:
            mismatches += 1

        core_ms = (fpga_cycles / FPGA_CLK_HZ) * 1000.0
        rtt_ms = sum(rtts_ms) / len(rtts_ms)
        skip_pct = 100.0 * (1.0 - (fpga_adds / float(DENSE_MACS)))

        print(
            f"{win_id:>2}  {name:<26} {str(list(ref_res.counts)):<17} {str(list(fpga_counts)):<17} "
            f"0x{fpga_status:02X} {'EXACT' if is_match else 'FAIL!':>5}  "
            f"{fpga_cycles:>6} {core_ms:>8.3f} {fpga_adds:>7} {skip_pct:>5.1f}% {rtt_ms:>8.3f}"
        )

        rows.append(
            {
                "id": win_id,
                "name": name,
                "bank_id": bank_id,
                "ref_counts": list(ref_res.counts),
                "fpga_counts": list(fpga_counts),
                "status_hex": f"0x{fpga_status:02X}",
                "bit_exact_match": is_match,
                "cycle_count": fpga_cycles,
                "core_latency_ms": round(core_ms, 4),
                "synapse_adds": fpga_adds,
                "mac_skip_pct": round(skip_pct, 2),
                "uart_rtt_ms": round(rtt_ms, 3),
                "uart_transport_est_ms": round(max(0.0, rtt_ms - core_ms), 3),
            }
        )

    print("=" * 112)
    avg_cyc = sum(int(r["cycle_count"]) for r in rows) / len(rows)
    avg_core = sum(float(r["core_latency_ms"]) for r in rows) / len(rows)
    avg_adds = sum(int(r["synapse_adds"]) for r in rows) / len(rows)
    avg_rtt = sum(float(r["uart_rtt_ms"]) for r in rows) / len(rows)
    print(
        f"[SUMMARY] Matched: {len(rows) - mismatches}/{len(rows)} windows bit-exact | "
        f"Mean cycles: {avg_cyc:.0f} ({avg_core:.3f} ms @ 27 MHz) | "
        f"Mean synapse_adds: {avg_adds:.0f}/{DENSE_MACS} | "
        f"Mean RTT: {avg_rtt:.3f} ms"
    )

    if csv_out is not None:
        csv_out.parent.mkdir(parents=True, exist_ok=True)
        with csv_out.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        print(f"[CSV] Saved replay telemetry -> {csv_out}")

    return 0 if mismatches == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay golden 128-tick SNN rasters to Tang Nano 9K over UART")
    parser.add_argument("--port", type=str, default=None, help="Serial port (e.g. COM5 or /dev/ttyUSB1)")
    parser.add_argument("--baud", type=int, default=115_200, help="UART baud rate (default: 115200)")
    parser.add_argument("--timeout", type=float, default=1.0, help="Serial read timeout in seconds")
    parser.add_argument("--bank0-only", action="store_true", help="Replay only Bank 0 boot-ROM windows (no 0xAA 0x57)")
    parser.add_argument("--no-telem-cmd", action="store_true", help="Skip 0xAA 0x56 hardware synapse_adds readback")
    parser.add_argument("--repeats", type=int, default=1, help="Timed repeats per window for RTT averaging")
    parser.add_argument("--csv", type=Path, default=None, help="Optional CSV path to log benchmark table")
    parser.add_argument("--self-test", action="store_true", help="Run offline byte-exact protocol loopback test")
    args = parser.parse_args()

    if args.self_test:
        banks, _ = snn.make_windows()
        emu = FakeTang(banks[0], baud=args.baud)
        return run_replay(
            emu,
            bank0_only=args.bank0_only,
            query_telem=not args.no_telem_cmd,
            repeats=args.repeats,
            csv_out=args.csv,
            baud=args.baud,
        )

    if not args.port:
        ports = list_ports()
        print("Error: specify --port COMx (or --self-test for offline verification).", file=sys.stderr)
        if ports:
            print("Detected serial ports:", file=sys.stderr)
            for p in ports:
                print(f"  - {p}", file=sys.stderr)
        else:
            print("No active COM ports currently detected on host.", file=sys.stderr)
        return 2

    import serial

    ser = serial.Serial(port=args.port, baudrate=args.baud, timeout=args.timeout)
    try:
        time.sleep(0.05)
        return run_replay(
            ser,
            bank0_only=args.bank0_only,
            query_telem=not args.no_telem_cmd,
            repeats=args.repeats,
            csv_out=args.csv,
            baud=args.baud,
        )
    finally:
        ser.close()


if __name__ == "__main__":
    sys.exit(main())
