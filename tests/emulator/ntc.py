# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Heater NTC model, using the firmware's own resistance table (RAM 0x20000204, 166 entries, -16..149 C)."""
import struct
def table(d): return struct.unpack('<166I', d.mu.mem_read(0x20000204, 166 * 4))
def temp_from_r(tbl, r):
    i = 0
    while i < 166 and r < tbl[i]: i += 1
    if i == 0 or i == 166: return -0x8000
    return (10 * (tbl[i - 1] - r)) // (tbl[i - 1] - tbl[i]) + 10 * i - 160
def adc_for_temp(tbl, c):
    """ADC code (12-bit, 4.7k pull-up) whose firmware reading is closest to c (deg C)."""
    best = None
    for adc in range(1, 4095):
        r = 4700 * adc // (4096 - adc)
        t = temp_from_r(tbl, r)
        if t == -0x8000: continue
        e = abs(t - c * 10)
        if best is None or e < best[0]: best = (e, adc)
    return best[1]
