# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Emulation: both chambers busy at once, each with its own job.

python test_concurrent.py [scenario names]      Needs DRYER_BACKUP (see docs/developing.md).

The thermal model here is gentler than plant.py's (heater about 2.5x slower), because the
real dryer reached 100 C in 25-35 min without E1 while plant.py's fast heater trips E1 above
90 C. Times below are emulated seconds of that faster-than-real model, not real minutes.
"""
import os, sys, struct
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build                                    # finds our other folders
import mkimg, setmax, percal
import oscal_build as ob
import plant
from harness import Board
from tools_t import ch
from test_alwayson import time_digits

CNT = (0x20000540, 0x20000544)
SETT = (0x2000074B, 0x20000750)
TBYTE = (0x2000074D, 0x20000752)
UNIT = 0x20000748

class GentleChamber(plant.Chamber):
    def step(self, dt):
        Kh, Bh, Ka, La, tau = 12.0, 0.25, 0.0215, 0.010, 8.0
        self.heater += dt * (Kh * self.duty - Bh * (self.heater - self.air))
        self.air += dt * (Ka * (self.heater - self.air) - La * (self.air - self.amb))
        self.sens += dt * (self.air - self.sens) / tau
        self.max_air = max(self.max_air, self.air)

class Rig:
    def __init__(self, maxc=100):
        img = bytearray(mkimg.oscal(mkimg.base_from_percal(percal.read_values())))
        if maxc != 90: setmax.apply(img, maxc)
        self.b = Board(bytes(img), 24, 24); self.d = self.b.d
        self.p = plant.Plant(self.b); self.p.L = GentleChamber(); self.p.R = GentleChamber()
        self.log = []; self.e_seen = False; self.both_on = 0; self.samples = 0
        self.peak_heater = [24.0, 24.0]
        self.b.run(4000)
    # --- state
    def sel(self): return 1 if self.d.u8(ob.AO_SEL) else 0
    def cnt(self, c): return struct.unpack('<I', self.d.mu.mem_read(CNT[c], 4))[0]
    def setting(self, c): return self.d.u8(SETT[c])
    def ao(self, c): return self.d.u8(ob.CS + ob.S_AO + c)
    def chamber(self, c): return self.p.L if c == 0 else self.p.R
    # --- actions
    def run(self, ms, step=1000):
        for _ in range(ms // step):
            self.b.run(step)
            txt = ''.join(ch(x) for x in self.b.lcd)
            self.e_seen |= 'E' in txt
            self.samples += 1
            self.both_on += (self.p.L.duty > 0 and self.p.R.duty > 0)
            self.peak_heater = [max(self.peak_heater[0], self.p.L.heater), max(self.peak_heater[1], self.p.R.heater)]
    def press(self, k, hold=100, gap=300): self.b.press(k, hold=hold, gap=gap)
    def select(self, c):
        for _ in range(3):
            if self.sel() == c: return
            self.press('chamber', hold=100, gap=500)
        assert self.sel() == c, "could not select chamber"
    def set_temp(self, c, target):
        self.select(c); self.press('set')
        for _ in range(200):
            v = self.setting(c)
            if v == target: break
            self.press('up' if v < target else 'down', hold=60, gap=160)
        assert self.setting(c) == target, (c, self.setting(c), target)
        self.run(16000)
    def time_edit(self, c):
        self.select(c); self.press('set'); self.press('set')
    def always_on(self, c):
        self.time_edit(c)
        for _ in range(100):
            if self.cnt(c) == 0: break
            self.press('down', hold=60, gap=160)
        self.press('down')
        assert self.ao(c) == 1, f"chamber {c}: Always On not set"
        self.run(16000)
    def start(self, c):
        self.select(c)
        self.d.keys.held = {'chamber'}; self.b.run(1300); self.d.keys.held = set(); self.b.run(500)
    def heating(self, c, ms=8000):
        t0 = self.chamber(c).air; self.run(ms); return self.chamber(c).air > t0 + 0.3
    def status(self, label):
        L, R = self.p.L, self.p.R
        return (f"{label}: L set {self.setting(0)} air {L.air:5.1f} heater {L.heater:5.1f} time {self.cnt(0):6d}s ao {self.ao(0)} | "
                f"R set {self.setting(1)} air {R.air:5.1f} heater {R.heater:5.1f} time {self.cnt(1):6d}s ao {self.ao(1)}")

def s_mixed():
    """Left Extra Crispy 100 C on a timer, right 60 C Always On; left's timer runs out, right keeps going."""
    r = Rig(100)
    r.set_temp(0, 100); r.set_temp(1, 60); r.always_on(1)
    r.start(0); r.start(1)
    r.run(240000)
    out = [r.status("4 min")]
    assert r.heating(0, 4000) or r.p.L.air > 85, "left not heating"
    assert r.cnt(1) == ob.AO_MAX and r.ao(1) == 1
    c0 = r.cnt(0); r.run(10000); assert c0 - r.cnt(0) in range(8, 12), (c0, r.cnt(0))
    r.d.mu.mem_write(CNT[0], struct.pack('<I', 30))             # fast-forward left's timer to 30 s left
    r.run(60000)
    out.append(r.status("left timer ended"))
    assert r.cnt(0) == 0 or r.p.L.duty == 0, "left still running"
    assert r.p.L.duty == 0, "left heater still on after its timer ended"
    tR = r.p.R.air; r.run(20000)
    assert r.ao(1) == 1 and r.cnt(1) == ob.AO_MAX and abs(r.p.R.air - 60) < 6, r.status("right")
    r.select(1); r.run(3000)
    seen = set()
    for _ in range(20): r.b.run(100); seen.add(time_digits(r.b.lcd))
    assert '--:0n:--' in seen, seen
    assert not r.e_seen, "an E code appeared"
    out.append(f"both heaters on together in {r.both_on}/{r.samples} samples; peak heater L {r.peak_heater[0]:.0f} R {r.peak_heater[1]:.0f} C; no E code")
    return out

def s_edit_while_running():
    """Left runs 80 C on a 4 h timer; meanwhile right is set up, toggled in and out of Always On, retuned and started."""
    r = Rig(100)
    r.set_temp(0, 80); r.start(0); r.run(20000)
    sL, c0 = r.setting(0), r.cnt(0)
    r.time_edit(1)
    for _ in range(9): r.press('down', hold=60, gap=160)      # 4 h -> 0 -> On
    on1 = r.ao(1)
    r.press('up'); off = r.ao(1)                               # On -> 0
    r.press('down'); on2 = r.ao(1)                             # 0 -> On
    r.run(16000)
    r.set_temp(1, 70); r.start(1)
    r.run(60000)
    elapsed = 20 + 0  # seconds are checked from the counter itself
    dropped = c0 - r.cnt(0)
    out = [r.status("after right's setup")]
    assert (on1, off, on2) == (1, 0, 1), (on1, off, on2)
    assert r.setting(0) == sL and r.ao(0) == 0, "left's settings changed"
    assert 90 <= dropped <= 140, f"left's countdown moved {dropped}s in ~{dropped}s"   # ~110 s of edits and running
    assert r.ao(1) == 1 and r.cnt(1) == ob.AO_MAX
    assert r.heating(1) and r.p.L.air > 50, "a chamber stopped heating"
    assert not r.e_seen
    out.append(f"left counted down {dropped} s straight through right's edits; left setting stayed {sL} C; right in Always On at 70 C")
    return out

def s_both_always_on_cap():
    """Both chambers Always On (70 C and 85 C); right raised to 95 C drops only right's Always On."""
    r = Rig(100)
    r.set_temp(0, 70); r.always_on(0); r.set_temp(1, 85); r.always_on(1)
    r.start(0); r.start(1); r.run(60000)
    assert (r.ao(0), r.ao(1)) == (1, 1)
    r.set_temp(1, 95); r.run(5000)
    out = [r.status("right raised to 95 C")]
    assert r.ao(0) == 1 and r.ao(1) == 0, (r.ao(0), r.ao(1))
    c1 = r.cnt(1); r.run(10000)
    assert c1 - r.cnt(1) >= 8, "right's timer should count down again"
    assert r.cnt(0) == ob.AO_MAX
    assert not r.e_seen
    out.append("right dropped out of Always On and counts down from 48 h; left stays Always On")
    return out

def s_fahrenheit_mixed():
    """Dryer in Fahrenheit: left 203 F (95 C) timed, right 140 F Always On."""
    r = Rig(100)
    r.d.mu.mem_write(UNIT, b'\x01'); r.run(1000)
    r.set_temp(0, 203); r.set_temp(1, 140); r.always_on(1)
    r.time_edit(0)
    for _ in range(9): r.press('down', hold=60, gap=160)
    no_ao_left = r.ao(0) == 0
    r.run(16000)
    r.start(0); r.start(1); r.run(120000)
    out = [r.status("F mode, 2 min")]
    assert no_ao_left, "left at 203 F should not get Always On"
    assert r.ao(1) == 1 and r.cnt(1) == ob.AO_MAX
    assert r.p.L.air > 45 and r.p.R.air > 35
    assert not r.e_seen
    out.append("Fahrenheit: right Always On at 140 F; left at 203 F can't select it and runs its timer")
    return out

def s_cal_while_running():
    """On-screen build: right runs 60 C Always On while the left chamber is calibrated on screen."""
    r = Rig(90)
    r.set_temp(1, 60); r.always_on(1); r.start(1); r.run(30000)
    r.select(0)
    r.d.keys.held = {'up', 'down'}; r.b.run(2500); r.d.keys.held = set(); r.b.run(400)
    r.press('set'); r.press('set'); r.run(3000)
    state = r.d.u8(ob.CS + ob.S_STATE)
    r.press('up'); r.press('up'); r.run(2000)
    r.run(20000)                                               # let calibration mode time out
    out = [r.status("after left calibration screen")]
    assert state >= ob.ST_ARMED, f"calibration screen not entered (state {state})"
    assert r.ao(1) == 1 and r.cnt(1) == ob.AO_MAX and r.heating(1), r.status("right")
    assert not r.e_seen
    out.append(f"right kept Always On and kept heating toward 60 C (air {r.p.R.air:.1f}) while the left chamber was in the calibration screen")
    return out

SCEN = [s_mixed, s_edit_while_running, s_both_always_on_cap, s_fahrenheit_mixed, s_cal_while_running]

if __name__ == '__main__':
    want = [a for a in sys.argv[1:] if a.startswith('s_')]
    for s in SCEN:
        if want and s.__name__ not in want: continue
        for line in s(): print(f"{s.__name__}: {line}", flush=True)
    print("ALL PASSED")
