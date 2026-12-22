# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Per-chamber temperature calibration patch for the Space Pi X4 Lite.

Factory firmware converts each chamber's sensor with ONE formula
    T = raw * 200 / 2^20 - 50          (0x08000918..0x0800092A, constants at 0x0A90/0x0A94)
so both chambers share one calibration. On the test unit the two sensors differ
(left reads ~2.8 C high, right reads 3..7 C low and its error grows with temperature),
so one shared constant can't make both accurate.

This patch replaces the offset load at 0x08000924 (vldr s0, =50.0) with a BL to a
small routine in empty flash at 0x08007000. The routine checks which sensor is being
converted (r4 == [0x2000013C] -> left), multiplies the scaled reading by that chamber's
scale factor and loads that chamber's offset, so each chamber gets its own straight line:
    T = k * (raw * 200 / 2^20) - C1
It returns with LR restored to -128 (0xFFFFFF80), the value the caller set at 0x0800087C
and uses as an "invalid reading" marker; r0/r1 are dead at this point.

Routine (Thumb-2, 32 bytes) + literal 0x2000013C + table {C1_left, k_left, C1_right, k_right}:
    08007000  mov   r0, lr
    08007002  ldr   r1, [pc, #0x1c]      ; =0x2000013C
    08007004  ldr   r1, [r1]             ; left sensor struct
    08007006  cmp   r1, r4
    08007008  adr   r1, #0x18            ; table (left)
    0800700a  it    ne
    0800700c  addne r1, #8               ; table (right)
    0800700e  vldr  s0, [r1, #4]         ; k
    08007012  vmul.f32 s3, s3, s0
    08007016  vldr  s0, [r1]             ; C1
    0800701a  mvn   lr, #0x7f
    0800701e  bx    r0
"""
import os
import struct

BL_OFF = 0x0924
BL_BYTES = bytes.fromhex("06f06cfb")          # bl #0x08007000
FACTORY_924 = bytes.fromhex("9fed5b0a")       # vldr s0, [pc, #0x16c]  (=50.0)
CAVE_OFF = 0x7000
CAVE_CODE = bytes.fromhex(
    "704607490968a14206a118bf083191ed010a61ee801a91ed000a6ff07f0e0047"
    "3c010020")                                # code + literal 0x2000013C
CAVE_LEN = len(CAVE_CODE) + 16                 # + table of 4 floats

HERE = os.path.dirname(os.path.abspath(__file__))
CAL_FILE = os.path.join(HERE, "per_chamber_calibration.txt")

# Test unit values (2026-11-19/20 thermocouple sweep, 45-90 C, see the .txt file)
DEFAULTS = {"left_scale": 1.11219, "left_offset": 59.36770,     # developer's dryer, probe at
            "right_scale": 1.09486, "right_offset": 57.69876}    # the spool, 13 points 11-27/28
LIMITS = {"scale": (0.80, 1.30), "offset": (30.0, 80.0)}


def read_values(path=CAL_FILE):
    vals = dict(DEFAULTS)
    if os.path.isfile(path):
        for line in open(path, encoding="utf-8", errors="replace"):
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = (s.strip() for s in line.split("=", 1))
                if k in vals:
                    vals[k] = float(v)
    for side in ("left", "right"):
        lo, hi = LIMITS["scale"]
        if not lo <= vals[side + "_scale"] <= hi:
            raise ValueError(f"{side}_scale {vals[side + '_scale']} outside {lo}..{hi}")
        lo, hi = LIMITS["offset"]
        if not lo <= vals[side + "_offset"] <= hi:
            raise ValueError(f"{side}_offset {vals[side + '_offset']} outside {lo}..{hi}")
    return vals


def is_patched(buf):
    return bytes(buf[BL_OFF:BL_OFF + 4]) == BL_BYTES and \
        bytes(buf[CAVE_OFF:CAVE_OFF + len(CAVE_CODE)]) == CAVE_CODE


def strip(buf):
    """Undo the patch in a bytearray (back to the shared factory formula)."""
    if is_patched(buf):
        buf[BL_OFF:BL_OFF + 4] = FACTORY_924
        buf[CAVE_OFF:CAVE_OFF + CAVE_LEN] = b"\xff" * CAVE_LEN
    return buf


def apply(buf, vals):
    """Apply the patch to a bytearray that has the factory formula and blank cave."""
    if bytes(buf[BL_OFF:BL_OFF + 4]) != FACTORY_924:
        raise ValueError("unexpected bytes at 0x0924")
    if any(b != 0xFF for b in buf[CAVE_OFF:CAVE_OFF + CAVE_LEN]):
        raise ValueError("flash at 0x7000 is not empty")
    if struct.unpack("<f", bytes(buf[0x0A94:0x0A98]))[0] != 50.0:
        raise ValueError("calibration constant is not the factory 50.0 - use calibration 0")
    buf[BL_OFF:BL_OFF + 4] = BL_BYTES
    buf[CAVE_OFF:CAVE_OFF + CAVE_LEN] = CAVE_CODE + struct.pack(
        "<ffff", vals["left_offset"], vals["left_scale"],
        vals["right_offset"], vals["right_scale"])
    return buf


def describe(vals):
    out = []
    for side in ("left", "right"):
        k, c = vals[side + "_scale"], vals[side + "_offset"]
        # display = k*(S+50) - c  where S is the factory reading
        out.append(f"{side:5s}: display = {k:.4f} x factory reading {k*50 - c:+.2f} C")
    return out
