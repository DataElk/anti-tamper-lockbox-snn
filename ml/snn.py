#!/usr/bin/env python3
"""fixed point reference model and test vector generator for the 6 16 4 lif snn"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass
from operator import index
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

N_IN = 6
N_HID = 16
N_OUT = 4
N_WEIGHTS_IH = N_IN * N_HID
N_WEIGHTS_HO = N_HID * N_OUT
N_WEIGHTS = N_WEIGHTS_IH + N_WEIGHTS_HO
T_WINDOW = 128

SHIFT_HID = 3
SHIFT_OUT = 4
V_TH = 64

INT8_MIN, INT8_MAX = -128, 127
INT16_MIN, INT16_MAX = -32768, 32767
INT18_MIN, INT18_MAX = -131072, 131071
INT21_MIN, INT21_MAX = -(1 << 20), (1 << 20) - 1

UART_SYNC_0 = 0xAA
UART_SYNC_1 = 0x55


@dataclass(frozen=True)
class SNNResult:
    counts: Tuple[int, int, int, int]
    pred_class: int
    abstain: bool
    zero_flag: bool
    tie_flag: bool
    tamper_flag: bool
    status_byte: int
    final_v_hid: Tuple[int, ...]
    final_v_out: Tuple[int, ...]
    trace: Optional[List[Dict[str, object]]] = None


def check_range(val: int, lo: int, hi: int, name: str) -> int:
    ival = int(val)
    if not (lo <= ival <= hi):
        raise ValueError(f"{name}={ival} outside [{lo}, {hi}]")
    return ival


def to_hex_twos(val: int, bits: int) -> str:
    mask = (1 << bits) - 1
    width = (bits + 3) // 4
    return f"{(int(val) & mask):0{width}x}"


def encode_deltas(samples: Sequence[Sequence[int]], theta: int) -> List[int]:
    """turn 128 xyz samples into 128 6 bit delta spike masks"""
    if len(samples) != T_WINDOW:
        raise ValueError(f"Expected {T_WINDOW} XYZ samples, got {len(samples)}")
    # turn into plain python int before negating unsigned scalars
    theta = index(theta)
    if theta < 1:
        raise ValueError(f"theta must be >= 1 so + and - channels are mutually exclusive, got {theta}")

    masks: List[int] = [0] * T_WINDOW
    prev_x, prev_y, prev_z = (
        check_range(samples[0][0], INT16_MIN, INT16_MAX, "x[0]"),
        check_range(samples[0][1], INT16_MIN, INT16_MAX, "y[0]"),
        check_range(samples[0][2], INT16_MIN, INT16_MAX, "z[0]"),
    )

    for t in range(1, T_WINDOW):
        cur_x = check_range(samples[t][0], INT16_MIN, INT16_MAX, f"x[{t}]")
        cur_y = check_range(samples[t][1], INT16_MIN, INT16_MAX, f"y[{t}]")
        cur_z = check_range(samples[t][2], INT16_MIN, INT16_MAX, f"z[{t}]")

        dx = cur_x - prev_x
        dy = cur_y - prev_y
        dz = cur_z - prev_z

        m = 0
        if dx >= theta:
            m |= 0x01
        elif dx <= -theta:
            m |= 0x02

        if dy >= theta:
            m |= 0x04
        elif dy <= -theta:
            m |= 0x08

        if dz >= theta:
            m |= 0x10
        elif dz <= -theta:
            m |= 0x20

        masks[t] = m
        prev_x, prev_y, prev_z = cur_x, cur_y, cur_z

    return masks


def lif_leak(v: int, s: int) -> int:
    """21 bit leak rounded toward zero so minus 1 doesnt get stuck"""
    # keep as python ints so shifts dont wrap fixed width types
    v = check_range(index(v), INT16_MIN, INT16_MAX, "v")
    s = index(s)
    if s not in (SHIFT_HID, SHIFT_OUT):
        raise ValueError(f"Unsupported shift decay s={s}")

    u = (v << s) - v
    check_range(u, INT21_MIN, INT21_MAX, "u_21bit")

    bias = ((1 << s) - 1) if u < 0 else 0
    u_adj = u + bias
    check_range(u_adj, INT21_MIN, INT21_MAX, "u_adj_21bit")

    v_leak = u_adj >> s
    return check_range(v_leak, INT16_MIN, INT16_MAX, "v_leak")


def sat_int16(x: int) -> int:
    """clamp sum into signed int16"""
    if x > INT16_MAX:
        return INT16_MAX
    if x < INT16_MIN:
        return INT16_MIN
    return int(x)


def lif_neuron_step(v: int, syn_sum: int, s: int, v_th: int = V_TH) -> Tuple[int, int, int, int]:
    """run one lif neuron step and return leak clamped spike and next v"""
    syn_sum = check_range(syn_sum, INT18_MIN, INT18_MAX, "syn_sum")
    v_leak = lif_leak(v, s)
    v_clamped = sat_int16(v_leak + syn_sum)
    if v_clamped >= v_th:
        return v_leak, v_clamped, 1, 0
    return v_leak, v_clamped, 0, v_clamped


def compute_status(counts: Sequence[int], rx_err: bool = False, valid: bool = True) -> Tuple[int, bool, bool, bool, bool, int]:
    """pick winning class check ties and pack status byte"""
    if len(counts) != N_OUT:
        raise ValueError(f"Expected {N_OUT} counts, got {len(counts)}")
    c = [check_range(x, 0, 255, f"count[{i}]") for i, x in enumerate(counts)]

    max_count = max(c)
    winners = [idx for idx, val in enumerate(c) if val == max_count]
    pred_class = winners[0]

    zero_flag = max_count == 0
    tie_flag = (max_count > 0) and (len(winners) > 1)
    abstain = zero_flag or tie_flag
    tamper_flag = (not abstain) and (pred_class in (2, 3))

    status_byte = (
        (pred_class & 0x03)
        | ((1 if abstain else 0) << 2)
        | ((1 if zero_flag else 0) << 3)
        | ((1 if tie_flag else 0) << 4)
        | ((1 if tamper_flag else 0) << 5)
        | ((1 if valid else 0) << 6)
        | ((1 if rx_err else 0) << 7)
    )
    return pred_class, abstain, zero_flag, tie_flag, tamper_flag, status_byte


def run_snn(
    masks: Sequence[int],
    weights: Sequence[int],
    return_trace: bool = False,
) -> SNNResult:
    """run one 128 tick window through the 6 16 4 lif snn"""
    if len(masks) != T_WINDOW:
        raise ValueError(f"Expected {T_WINDOW} mask bytes, got {len(masks)}")
    if len(weights) != N_WEIGHTS:
        raise ValueError(f"Expected {N_WEIGHTS} int8 weights, got {len(weights)}")

    w = [check_range(val, INT8_MIN, INT8_MAX, f"W[{idx}]") for idx, val in enumerate(weights)]

    v_hid = [0] * N_HID
    v_out = [0] * N_OUT
    counts = [0] * N_OUT
    trace: Optional[List[Dict[str, object]]] = [] if return_trace else None

    for t in range(T_WINDOW):
        mask = int(masks[t]) & 0x3F

        # hidden layer update
        hid_spikes = [0] * N_HID
        for h in range(N_HID):
            syn_h = 0
            for i in range(N_IN):
                if (mask >> i) & 1:
                    syn_h += w[i * N_HID + h]
            check_range(syn_h, INT18_MIN, INT18_MAX, "syn_h")
            _, _, spk_h, v_hid[h] = lif_neuron_step(v_hid[h], syn_h, SHIFT_HID, V_TH)
            hid_spikes[h] = spk_h

        # output layer updates on the same tick
        out_spikes = [0] * N_OUT
        for o in range(N_OUT):
            syn_o = 0
            for h in range(N_HID):
                if hid_spikes[h]:
                    syn_o += w[N_WEIGHTS_IH + h * N_OUT + o]
            check_range(syn_o, INT18_MIN, INT18_MAX, "syn_o")
            _, _, spk_o, v_out[o] = lif_neuron_step(v_out[o], syn_o, SHIFT_OUT, V_TH)
            out_spikes[o] = spk_o
            if spk_o:
                counts[o] = min(255, counts[o] + 1)

        if trace is not None:
            trace.append(
                {
                    "tick": t,
                    "mask": mask,
                    "hid_spikes": tuple(hid_spikes),
                    "out_spikes": tuple(out_spikes),
                    "v_hid": tuple(v_hid),
                    "v_out": tuple(v_out),
                    "counts": tuple(counts),
                }
            )

    pred_class, abstain, zero_flag, tie_flag, tamper_flag, status_byte = compute_status(counts)
    return SNNResult(
        counts=(counts[0], counts[1], counts[2], counts[3]),
        pred_class=pred_class,
        abstain=abstain,
        zero_flag=zero_flag,
        tie_flag=tie_flag,
        tamper_flag=tamper_flag,
        status_byte=status_byte,
        final_v_hid=tuple(v_hid),
        final_v_out=tuple(v_out),
        trace=trace,
    )


def xor_checksum(payload: bytes) -> int:
    chk = 0
    for b in payload:
        chk ^= b
    return chk


def pack_infer_req(masks: Sequence[int]) -> bytes:
    if len(masks) != T_WINDOW:
        raise ValueError(f"Expected {T_WINDOW} mask bytes, got {len(masks)}")
    body = bytes([UART_SYNC_0, UART_SYNC_1] + [int(m) & 0x3F for m in masks])
    return body + bytes([xor_checksum(body)])


def pack_infer_reply(counts: Sequence[int], status_byte: int, cycles: int) -> bytes:
    if len(counts) != N_OUT:
        raise ValueError(f"Expected {N_OUT} counts, got {len(counts)}")
    cyc_bytes = int(cycles & 0xFFFFFFFF).to_bytes(4, byteorder="little", signed=False)
    body = bytes([UART_SYNC_0, UART_SYNC_1, counts[0], counts[1], counts[2], counts[3], status_byte & 0xFF]) + cyc_bytes
    return body + bytes([xor_checksum(body)])


def _bank0() -> List[int]:
    """default boot weights for classes 0 to 3"""
    w = [0] * N_WEIGHTS
    # knock detectors on x and z hits
    for h in range(0, 4):
        w[0 * 16 + h] = 48
        w[4 * 16 + h] = 48
        w[1 * 16 + h] = -64
        w[5 * 16 + h] = -64
        w[96 + h * 4 + 0] = 44
        w[96 + h * 4 + 3] = -20
    # slide detectors on steady y motion
    for h in range(4, 8):
        w[2 * 16 + h] = 40
        w[3 * 16 + h] = -64
        w[96 + h * 4 + 1] = 42
        w[96 + h * 4 + 2] = -28
    # pry detectors on uneven back and forth
    for h in range(8, 12):
        w[0 * 16 + h] = 38
        w[1 * 16 + h] = 38
        w[3 * 16 + h] = 36
        w[4 * 16 + h] = -32
        w[96 + h * 4 + 2] = 42
        w[96 + h * 4 + 0] = -16
    # saw detectors on fast vibration
    for h in range(12, 16):
        w[4 * 16 + h] = 44
        w[5 * 16 + h] = 44
        w[0 * 16 + h] = 18
        w[1 * 16 + h] = 18
        w[96 + h * 4 + 3] = 44
        w[96 + h * 4 + 0] = -28
    return w


def _bank1() -> List[int]:
    """weights for checking leak rounding and threshold edge"""
    w = [0] * N_WEIGHTS
    probe_vals = [-1, -2, -7, -8, -9, -15, -16, -17, -63, -64, -128, 1, 7, 8, 63, 64]
    for h, val in enumerate(probe_vals):
        w[0 * 16 + h] = val
    out_probes = [-1, -15, -16, 63]
    for o, val in enumerate(out_probes):
        w[96 + 15 * 4 + o] = val
    w[1 * 16 + 14] = 1
    w[96 + 14 * 4 + 3] = 2
    return w


def _bank2() -> List[int]:
    """extreme weights to push membranes into clamping rails"""
    w = [0] * N_WEIGHTS
    for h in range(N_HID):
        for i in (0, 1, 2):
            w[i * 16 + h] = 127
        for i in (3, 4, 5):
            w[i * 16 + h] = -128
        w[96 + h * 4 + 0] = -128
        w[96 + h * 4 + 1] = 127
        w[96 + h * 4 + 2] = -128 if (h % 2 == 0) else 60
        w[96 + h * 4 + 3] = -64
    return w


def _bank3() -> List[int]:
    """symmetric paths that force 2 3 and 4 way ties"""
    w = [0] * N_WEIGHTS
    w[0 * 16 + 0] = 80
    w[96 + 0 * 4 + 0] = 80
    w[96 + 0 * 4 + 1] = 80

    w[1 * 16 + 1] = 80
    w[96 + 1 * 4 + 2] = 80
    w[96 + 1 * 4 + 3] = 80

    w[2 * 16 + 2] = 80
    w[96 + 2 * 4 + 1] = 80
    w[96 + 2 * 4 + 2] = 80
    w[96 + 2 * 4 + 3] = 80

    w[3 * 16 + 3] = 80
    for o in range(N_OUT):
        w[96 + 3 * 4 + o] = 80
    return w


def _bank4(seed: int = 20261206) -> List[int]:
    """seeded random int8 weights"""
    rng = random.Random(seed)
    return [rng.randint(INT8_MIN, INT8_MAX) for _ in range(N_WEIGHTS)]


def make_lif_tests() -> List[Tuple[int, int, int, int, int, int, int]]:
    """build single step leak clamp and threshold test cases"""
    cases: List[Tuple[int, int, int]] = []

    probe_v = [
        -32768, -32767, -30720, -28672, -1024, -128,
        -65, -64, -63, -33, -32, -31, -17, -16, -15, -9, -8, -7, -3, -2, -1,
        0,
        1, 2, 3, 7, 8, 9, 15, 16, 17, 31, 32, 33, 63, 64, 65, 72, 73, 128, 1024, 32766, 32767,
    ]
    for s_sel in (0, 1):
        for v in probe_v:
            cases.append((v, 0, s_sel))

    # edge cases for int16 clamping and threshold 63 vs 64
    sat_cases = [
        (30000, 10000, 0),
        (32767, 4096, 0),
        (32767, 4097, 0),
        (32767, 131071, 1),
        (-30000, -10000, 0),
        (-32768, -2048, 1),
        (-32768, -2049, 1),
        (-32768, -4096, 0),
        (-32768, -4097, 0),
        (-32768, -131072, 1),
        (63, 8, 0),
        (63, 9, 0),
        (63, 4, 1),
        (63, 5, 1),
        (-16, 79, 1),
        (-16, 78, 1),
    ]
    cases.extend(sat_cases)

    vectors: List[Tuple[int, int, int, int, int, int, int]] = []
    for v_in, syn_sum, s_sel in cases:
        s = SHIFT_OUT if s_sel else SHIFT_HID
        v_leak, v_clamped, spike, v_next = lif_neuron_step(v_in, syn_sum, s, V_TH)
        vectors.append((v_in, syn_sum, s_sel, v_leak, v_clamped, spike, v_next))
    return vectors


def _rand_mask(rng: random.Random, p_axis: float) -> int:
    """random valid mask with at most one direction per axis"""
    m = 0
    for axis in range(3):
        if rng.random() < p_axis:
            sign_bit = 0 if rng.random() < 0.5 else 1
            m |= 1 << (2 * axis + sign_bit)
    return m


def make_windows() -> Tuple[List[List[int]], List[Dict[str, object]]]:
    """build the 5 weight banks and 24 test windows"""
    banks = [
        _bank0(),
        _bank1(),
        _bank2(),
        _bank3(),
        _bank4(20261206),
    ]

    rng = random.Random(0x5A17BEEF)
    raw_windows: List[Tuple[str, int, List[int]]] = []

    # bank 0 runs first so the testbench checks boot rom init
    raw_windows.append(("B0_W00_ALL_ZERO", 0, [0] * T_WINDOW))

    m_knock = [0] * T_WINDOW
    for t in (8, 9, 10, 11):
        m_knock[t] = 0x11
    raw_windows.append(("B0_W01_CLASS0_KNOCK", 0, m_knock))

    m_slide = [0] * T_WINDOW
    for t in range(8, 80, 2):
        m_slide[t] = 0x04
    raw_windows.append(("B0_W02_CLASS1_SLIDE", 0, m_slide))

    m_pry = [0] * T_WINDOW
    for t in range(8, 96, 3):
        m_pry[t] = 0x05 if (t % 2 == 0) else 0x0A
    raw_windows.append(("B0_W03_CLASS2_PRY", 0, m_pry))

    m_saw = [0] * T_WINDOW
    for t in range(1, T_WINDOW):
        m_saw[t] = 0x11 if (t % 2 == 0) else 0x22
    raw_windows.append(("B0_W04_CLASS3_SAW", 0, m_saw))

    # quiet follow up makes sure state resets between windows
    m_post_reset = [0] * T_WINDOW
    m_post_reset[120] = 0x01
    raw_windows.append(("B0_W05_CONSECUTIVE_RESET", 0, m_post_reset))

    m_decay_zero = [0] * T_WINDOW
    m_decay_zero[1] = 0x01
    raw_windows.append(("B1_W06_DECAY_TO_ZERO", 1, m_decay_zero))

    m_residual = [0] * T_WINDOW
    for t in (122, 125, 127):
        m_residual[t] = 0x01
    raw_windows.append(("B1_W07_SUBTHRESH_RESIDUALS", 1, m_residual))

    m_th_edge = [0] * T_WINDOW
    for t in range(10, 90, 8):
        m_th_edge[t] = 0x03
    raw_windows.append(("B1_W08_THRESH_63_VS_64", 1, m_th_edge))

    m_neg_rail = [0] * T_WINDOW
    for t in range(1, T_WINDOW):
        m_neg_rail[t] = 0x07
    raw_windows.append(("B2_W09_DEEP_NEG_RAIL", 2, m_neg_rail))

    m_rail_recover = [0] * T_WINDOW
    for t in range(1, 64):
        m_rail_recover[t] = 0x38
    for t in range(64, T_WINDOW):
        m_rail_recover[t] = 0x07
    raw_windows.append(("B2_W10_HYPERPOL_RECOVERY", 2, m_rail_recover))

    m_tie01 = [0] * T_WINDOW
    for t in (10, 30, 50, 70):
        m_tie01[t] = 0x01
    raw_windows.append(("B3_W11_TIE_2WAY_BENIGN", 3, m_tie01))

    m_tie23 = [0] * T_WINDOW
    for t in (12, 32, 52, 72, 92):
        m_tie23[t] = 0x02
    raw_windows.append(("B3_W12_TIE_2WAY_TAMPER", 3, m_tie23))

    m_tie123 = [0] * T_WINDOW
    for t in (15, 45, 75):
        m_tie123[t] = 0x04
    raw_windows.append(("B3_W13_TIE_3WAY", 3, m_tie123))

    m_tie4 = [0] * T_WINDOW
    for t in (20, 40, 60, 80, 100, 115):
        m_tie4[t] = 0x08
    raw_windows.append(("B3_W14_TIE_4WAY", 3, m_tie4))

    for idx in range(4):
        m_sparse = [0] + [_rand_mask(rng, 0.06) for _ in range(T_WINDOW - 1)]
        raw_windows.append((f"B4_W{15 + idx:02d}_SPARSE_{idx}", 4, m_sparse))

    for idx in range(3):
        m_dense = [0] + [_rand_mask(rng, 0.75) for _ in range(T_WINDOW - 1)]
        raw_windows.append((f"B4_W{19 + idx:02d}_DENSE_{idx}", 4, m_dense))

    m_full6 = [rng.randint(0, 0x3F) for _ in range(T_WINDOW)]
    raw_windows.append(("B4_W22_RAW_6BIT_STRESS", 4, m_full6))

    xyz_wave: List[Tuple[int, int, int]] = [(0, 0, 256)]
    xyz_wave.append((-32768, 32767, -32768))
    xyz_wave.append((32767, -32768, 32767))
    for t in range(3, T_WINDOW):
        xyz_wave.append(
            (
                int(400 * ((t % 5) - 2)),
                int(350 * (((t + 2) % 7) - 3)),
                int(256 + (600 if (t % 2 == 0) else -600)),
            )
        )
    m_encoded = encode_deltas(xyz_wave, theta=300)
    raw_windows.append(("B4_W23_DELTA_ENCODER_E2E", 4, m_encoded))

    records: List[Dict[str, object]] = []
    for win_id, (name, bank_id, masks) in enumerate(raw_windows):
        res = run_snn(masks, banks[bank_id])
        records.append(
            {
                "id": win_id,
                "name": name,
                "bank_id": bank_id,
                "masks": masks,
                "counts": list(res.counts),
                "pred_class": res.pred_class,
                "abstain": res.abstain,
                "zero_flag": res.zero_flag,
                "tie_flag": res.tie_flag,
                "tamper_flag": res.tamper_flag,
                "status_byte": res.status_byte,
                "final_v_hid": list(res.final_v_hid),
                "final_v_out": list(res.final_v_out),
            }
        )
    return banks, records


def self_check() -> None:
    """quick sanity checks on leak clamp delta and ties"""
    for s in (SHIFT_HID, SHIFT_OUT):
        assert lif_leak(0, s) == 0
        assert lif_leak(1, s) == 0
        assert lif_leak(-1, s) == 0
        for v in (1, 2, 7, 8, 9, 15, 16, 17, 63, 64, 65, 127, 1024, 32767):
            assert lif_leak(-v, s) == -lif_leak(v, s), f"Asymmetry at v={v}, s={s}"
    assert lif_leak(-32768, SHIFT_HID) == -28672
    assert lif_leak(-32768, SHIFT_OUT) == -30720

    assert lif_neuron_step(32767, 10000, SHIFT_HID) == (28671, 32767, 1, 0)
    assert lif_neuron_step(-32768, -10000, SHIFT_OUT) == (-30720, -32768, 0, -32768)
    assert lif_neuron_step(0, 63, SHIFT_HID) == (0, 63, 0, 63)
    assert lif_neuron_step(0, 64, SHIFT_HID) == (0, 64, 1, 0)

    xyz = [(0, 0, 0)] * T_WINDOW
    xyz[0] = (-32768, 32767, 0)
    xyz[1] = (32767, -32768, 0)
    masks = encode_deltas(xyz, theta=1000)
    assert masks[0] == 0x00
    assert masks[1] == (0x01 | 0x08)
    for m in masks:
        assert bin(m).count("1") <= 3

    banks, records = make_windows()
    assert len(banks) == 5
    assert len(records) == 24

    by_name = {r["name"]: r for r in records}
    assert by_name["B0_W00_ALL_ZERO"]["counts"] == [0, 0, 0, 0]
    assert by_name["B0_W00_ALL_ZERO"]["zero_flag"] is True
    assert by_name["B0_W00_ALL_ZERO"]["abstain"] is True
    assert by_name["B0_W01_CLASS0_KNOCK"]["pred_class"] == 0 and not by_name["B0_W01_CLASS0_KNOCK"]["abstain"]
    assert by_name["B0_W02_CLASS1_SLIDE"]["pred_class"] == 1 and not by_name["B0_W02_CLASS1_SLIDE"]["abstain"]
    assert by_name["B0_W03_CLASS2_PRY"]["pred_class"] == 2 and by_name["B0_W03_CLASS2_PRY"]["tamper_flag"] is True
    assert by_name["B0_W04_CLASS3_SAW"]["pred_class"] == 3 and by_name["B0_W04_CLASS3_SAW"]["tamper_flag"] is True

    assert by_name["B1_W06_DECAY_TO_ZERO"]["final_v_hid"] == [0] * N_HID
    assert by_name["B1_W06_DECAY_TO_ZERO"]["final_v_out"] == [0] * N_OUT

    assert by_name["B2_W09_DEEP_NEG_RAIL"]["final_v_out"][0] == -32752
    assert by_name["B2_W09_DEEP_NEG_RAIL"]["counts"][1] == 127

    assert by_name["B3_W11_TIE_2WAY_BENIGN"]["tie_flag"] is True and by_name["B3_W11_TIE_2WAY_BENIGN"]["abstain"] is True
    assert by_name["B3_W12_TIE_2WAY_TAMPER"]["tie_flag"] is True and by_name["B3_W12_TIE_2WAY_TAMPER"]["tamper_flag"] is False
    assert by_name["B3_W13_TIE_3WAY"]["tie_flag"] is True and by_name["B3_W13_TIE_3WAY"]["pred_class"] == 1
    assert by_name["B3_W14_TIE_4WAY"]["tie_flag"] is True and by_name["B3_W14_TIE_4WAY"]["pred_class"] == 0


def write_vectors(out_dir: Path) -> Dict[str, object]:
    """write mem hex files and manifest json for verilog sims"""
    out_dir.mkdir(parents=True, exist_ok=True)
    unit_vecs = make_lif_tests()
    banks, records = make_windows()

    init_lines = [to_hex_twos(v, 8) for v in banks[0]]
    (out_dir / "weights.mem").write_text("\n".join(init_lines) + "\n", encoding="ascii")

    bank_lines = [to_hex_twos(v, 8) for bank in banks for v in bank]
    (out_dir / "banks.mem").write_text("\n".join(bank_lines) + "\n", encoding="ascii")

    # packed 96 bit row is v_in syn_sum s_sel v_leak v_clamped spike v_next
    unit_lines: List[str] = []
    for v_in, syn_sum, s_sel, v_leak, v_clamped, spike, v_next in unit_vecs:
        packed = (
            f"{to_hex_twos(v_in, 16)}"
            f"{to_hex_twos(syn_sum, 20)}"
            f"{to_hex_twos(s_sel, 4)}"
            f"{to_hex_twos(v_leak, 16)}"
            f"{to_hex_twos(v_clamped, 16)}"
            f"{to_hex_twos(spike, 8)}"
            f"{to_hex_twos(v_next, 16)}"
        )
        assert len(packed) == 24
        unit_lines.append(packed)
    (out_dir / "lif_tests.mem").write_text("\n".join(unit_lines) + "\n", encoding="ascii")

    mask_lines = [to_hex_twos(m, 8) for rec in records for m in rec["masks"]]
    (out_dir / "masks.mem").write_text("\n".join(mask_lines) + "\n", encoding="ascii")

    # packed 48 bit row is bank_id count0 count1 count2 count3 status
    meta_lines: List[str] = []
    v_hid_lines: List[str] = []
    v_out_lines: List[str] = []
    for rec in records:
        c0, c1, c2, c3 = rec["counts"]
        packed_meta = (
            f"{to_hex_twos(int(rec['bank_id']), 8)}"
            f"{to_hex_twos(c0, 8)}"
            f"{to_hex_twos(c1, 8)}"
            f"{to_hex_twos(c2, 8)}"
            f"{to_hex_twos(c3, 8)}"
            f"{to_hex_twos(int(rec['status_byte']), 8)}"
        )
        assert len(packed_meta) == 12
        meta_lines.append(packed_meta)
        for vh in rec["final_v_hid"]:
            v_hid_lines.append(to_hex_twos(vh, 16))
        for vo in rec["final_v_out"]:
            v_out_lines.append(to_hex_twos(vo, 16))

    (out_dir / "expected.mem").write_text("\n".join(meta_lines) + "\n", encoding="ascii")
    (out_dir / "expected_hid.mem").write_text("\n".join(v_hid_lines) + "\n", encoding="ascii")
    (out_dir / "expected_out.mem").write_text("\n".join(v_out_lines) + "\n", encoding="ascii")

    manifest = {
        "n_unit_vectors": len(unit_vecs),
        "n_weight_banks": len(banks),
        "n_windows": len(records),
        "windows": [
            {
                "id": r["id"],
                "name": r["name"],
                "bank_id": r["bank_id"],
                "counts": r["counts"],
                "status_hex": f"0x{int(r['status_byte']):02X}",
                "pred_class": r["pred_class"],
                "abstain": r["abstain"],
                "zero_flag": r["zero_flag"],
                "tie_flag": r["tie_flag"],
                "tamper_flag": r["tamper_flag"],
                "final_v_out": r["final_v_out"],
            }
            for r in records
        ],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Bit-exact 6->16->4 LIF SNN reference & golden vector generator")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "fpga" / "tb" / "vectors",
        help="Output directory for golden .mem files",
    )
    args = parser.parse_args()

    self_check()
    manifest = write_vectors(args.out_dir)

    print("[PASS] Python SNN self-checks succeeded.")
    print(
        f"[GEN]  Exported {manifest['n_unit_vectors']} unit LIF vectors and "
        f"{manifest['n_windows']} full 128-tick window vectors across "
        f"{manifest['n_weight_banks']} weight banks -> {args.out_dir}"
    )
    print("-" * 82)
    print(f"{'ID':>2}  {'Window Case':<28} {'Bank':>4}  {'Counts':<18} {'Status':>6}  {'Flags'}")
    print("-" * 82)
    for w in manifest["windows"]:
        flags = []
        if w["abstain"]:
            flags.append("ABSTAIN")
        if w["zero_flag"]:
            flags.append("ZERO")
        if w["tie_flag"]:
            flags.append("TIE")
        if w["tamper_flag"]:
            flags.append("TAMPER")
        if not flags:
            flags.append(f"BENIGN_C{w['pred_class']}")
        print(
            f"{w['id']:>2}  {w['name']:<28} {w['bank_id']:>4}  "
            f"{str(w['counts']):<18} {w['status_hex']:>6}  {','.join(flags)}"
        )


if __name__ == "__main__":
    main()
