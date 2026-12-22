# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Emulation tests for the Always On drying timer, Celsius and Fahrenheit.

python test_alwayson.py [test names]       Needs DRYER_BACKUP (see docs/developing.md).
"""
import os, sys, struct
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build                                    # finds our other folders
import mkimg, setmax, percal
import oscal_build as ob
from harness import Board
from tools_t import INV

CNT = (0x20000540, 0x20000544)
TBYTE = (0x2000074D, 0x20000752)
SETT = (0x2000074B, 0x20000750)

UNIT = 0x20000748

def image(maxc=90):
    img = bytearray(mkimg.oscal(mkimg.base_from_percal(percal.read_values())))
    if maxc != 90: setmax.apply(img, maxc)
    return bytes(img)

def time_digits(lcd):
    """Decode the six time digits from frame bytes 2..8 ('?' for unknown glyphs, ' ' for blank)."""
    f = lcd[2:9]
    out = ''
    for i in range(6):
        g = ((f[i] >> 4) | ((f[i + 1] & 0x0F) << 4)) & 0xFE
        out += {0x26: 'n', 0x04: '-', 0x00: ' '}.get(g, INV.get(g, '?'))
    return out[0:2] + ':' + out[2:4] + ':' + out[4:6]

def colons(lcd): return bool(lcd[4] & 0x10) and bool(lcd[6] & 0x10)
def icons(lcd):  return bool(lcd[3] & 0x10) and bool(lcd[5] & 0x10) and bool(lcd[7] & 0x10)   # SET, UP, DOWN keys
def cnt(b, ch=0): return struct.unpack('<I', b.d.mu.mem_read(CNT[ch], 4))[0]
def ao(b, ch=0): return b.d.u8(ob.CS + ob.S_AO + ch)
def sel_addr(): return ob.AO_SEL
def fahrenheit(b): b.d.mu.mem_write(UNIT, b'\x01'); b.run(500)

def time_edit(b):
    b.press('set', hold=100, gap=300); b.press('set', hold=100, gap=300)

def show_frames(b, ms=2400, step=100):
    seen = set()
    for _ in range(ms // step):
        b.run(step); seen.add((time_digits(b.lcd), colons(b.lcd)))
    return seen

def t_down_past_zero():
    b = Board(image()); b.run(4000); time_edit(b)
    for i in range(8): b.press('down', hold=100, gap=300)        # 4 h -> 0.5 h ... -> 0
    assert cnt(b) == 0 and ao(b) == 0, (cnt(b), ao(b))
    b.press('down', hold=100, gap=300)
    assert ao(b) == 1 and cnt(b) == ob.AO_MAX and b.d.u8(TBYTE[0]) == 96, (ao(b), cnt(b))
    seen = show_frames(b)
    assert ('--:0n:--', True) in seen and ('  :  :  ', False) in seen, seen
    b.press('up', hold=100, gap=300)                               # ON -> 0 (factory zero)
    assert ao(b) == 0 and cnt(b) == 0, (ao(b), cnt(b))
    b.press('up', hold=100, gap=300)
    assert cnt(b) == 1800, cnt(b)
    return "DOWN past 0 h -> Always On (--:On:-- blinks, colons too); UP from On -> 0 h -> 0.5 h"

def t_up_past_48():
    b = Board(image()); b.run(4000); time_edit(b)
    for i in range(96 - 8): b.press('up', hold=60, gap=160)
    assert cnt(b) == ob.AO_MAX and ao(b) == 0, (cnt(b), ao(b))
    b.press('up', hold=100, gap=300)
    assert ao(b) == 1, ao(b)
    assert ('--:0n:--', True) in show_frames(b)
    b.press('down', hold=100, gap=300)                             # ON -> 48 h
    assert ao(b) == 0 and cnt(b) == ob.AO_MAX, (ao(b), cnt(b))
    b.run(2000); assert time_digits(b.lcd) in ('48:00:00', '  :  :  '), time_digits(b.lcd)
    b.press('down', hold=100, gap=300)
    assert cnt(b) == ob.AO_MAX - 1800, cnt(b)
    return "UP past 48 h -> Always On; DOWN from On -> 48 h -> 47.5 h"

def t_run_never_ends():
    b = Board(image(), 25, 25); b.run(4000); time_edit(b)
    for i in range(9): b.press('down', hold=100, gap=300)
    assert ao(b) == 1
    b.run(16000)                                                   # let time-edit mode time out
    b.d.keys.held = {'chamber'}; b.run(1300); b.d.keys.held = set()
    lo = ob.AO_MAX
    for i in range(30):
        b.run(2000); lo = min(lo, cnt(b))
    assert lo >= ob.AO_MAX - 2, lo
    assert ('--:0n:--', True) in show_frames(b)
    return f"run started in Always On: 60 s later the countdown is still at the top (min {lo} of {ob.AO_MAX} s)"

def t_cap_above_90():
    b = Board(image(100)); b.run(4000)
    b.press('set', hold=100, gap=300)                              # temperature edit
    for i in range(25): b.press('up', hold=60, gap=160)           # 75 -> 100
    b.run(16000)
    assert b.d.u8(SETT[0]) == 100, b.d.u8(SETT[0])
    time_edit(b)
    for i in range(9): b.press('down', hold=100, gap=300)
    assert ao(b) == 0 and cnt(b) == ob.AO_MAX, (ao(b), cnt(b))     # factory wrap 0 -> 48 h, no On
    return "setting 100 C: DOWN past 0 h wraps to 48 h as in the factory, no Always On"

def t_cap_drops_on():
    b = Board(image(100)); b.run(4000); time_edit(b)
    for i in range(9): b.press('down', hold=100, gap=300)
    assert ao(b) == 1
    b.run(16000)
    b.press('set', hold=100, gap=300)
    for i in range(20): b.press('up', hold=60, gap=160)           # 75 -> 95
    b.run(1000)
    assert b.d.u8(SETT[0]) == 95 and ao(b) == 0, (b.d.u8(SETT[0]), ao(b))
    return "Always On, then setting raised to 95 C: Always On drops, timer stays at 48 h"

def t_right_chamber_independent():
    b = Board(image()); b.run(4000)
    b.press('chamber', hold=100, gap=400)                          # select the other chamber
    sel = b.d.u8(sel_addr())
    time_edit(b)
    for i in range(9): b.press('down', hold=100, gap=300)
    ch = 1 if sel else 0
    assert ao(b, ch) == 1 and ao(b, 1 - ch) == 0, (sel, ao(b, 0), ao(b, 1))
    return f"Always On set on the selected chamber only (selected={'right' if ch else 'left'})"

def t_fahrenheit():
    """F mode: the record holds F. 177 F (81 C) allows Always On; 203 F (95 C) does not and drops it."""
    b = Board(image(100)); b.run(4000); fahrenheit(b)
    b.press('set', hold=100, gap=300)
    for i in range(10): b.press('up', hold=60, gap=200)          # 167 -> 177 F
    b.run(16000)
    assert b.d.u8(UNIT) == 1 and b.d.u8(SETT[0]) == 177, b.d.u8(SETT[0])
    time_edit(b)
    for i in range(9): b.press('down', hold=100, gap=300)
    assert ao(b) == 1, "177 F should allow Always On"
    b.run(16000)
    b.press('set', hold=100, gap=300)
    for i in range(30): b.press('up', hold=60, gap=160)           # -> 203 F (menu max at 100 C build)
    b.run(1000)
    assert b.d.u8(SETT[0]) == 203 and ao(b) == 0 and cnt(b) == ob.AO_MAX, (b.d.u8(SETT[0]), ao(b), cnt(b))
    b.run(16000); time_edit(b)
    b.press('up', hold=100, gap=300)                               # 48 h -> factory 0, no On
    assert ao(b) == 0 and cnt(b) == 0, (ao(b), cnt(b))
    b.press('down', hold=100, gap=300)                             # 0 -> factory 48 h, no On
    assert ao(b) == 0 and cnt(b) == ob.AO_MAX, (ao(b), cnt(b))
    return "Fahrenheit: Always On at 177 F; raising to 203 F drops it; at 203 F the timer wraps 48 h <-> 0 h with no On"

def t_icons_steady():
    """Only the time digits and colons blink: the key icons and every other segment in the
    time bytes stay as the factory shows them (V8.3 blinked the SET and UP icons)."""
    b = Board(image()); b.run(4000)
    fac = bytes(b.lcd[2:9])
    keep = [0xFF & ~m for m in ob.AO_MASK]
    keep[2] &= ~0x10; keep[4] &= ~0x10                              # colons blink with the text
    time_edit(b)
    for i in range(9): b.press('down', hold=100, gap=300)
    assert ao(b) == 1, ao(b)
    b.run(3000)                    # the factory briefly flashes the pressed key's icon itself
    on = off = 0
    for _ in range(40):
        b.run(100); f = bytes(b.lcd[2:9])
        assert icons(b.lcd), f.hex()
        for i in range(7):
            assert f[i] & keep[i] == fac[i] & keep[i], (i, f.hex(), fac.hex())
        if time_digits(b.lcd) == '--:0n:--' and colons(b.lcd): on += 1
        elif time_digits(b.lcd) == '  :  :  ' and not colons(b.lcd): off += 1
        else: raise AssertionError((time_digits(b.lcd), colons(b.lcd)))
    assert on and off, (on, off)
    return f"SET/UP/DOWN icons and other time-area segments steady; --:On:-- and colons blink ({on} on / {off} off)"

TESTS = [t_icons_steady, t_down_past_zero, t_up_past_48, t_run_never_ends, t_cap_above_90, t_cap_drops_on,
         t_right_chamber_independent, t_fahrenheit]

if __name__ == '__main__':
    want = [a for a in sys.argv[1:] if a.startswith('t_')]
    for t in TESTS:
        if want and t.__name__ not in want: continue
        print(t.__name__, '->', t(), flush=True)
    print("ALL PASSED")
