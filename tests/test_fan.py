# X4L: Dry Harder - the fan stays on while a chamber heats: emulation tests
"""python test_fan.py [scenario names]      Needs DRYER_BACKUP (see docs/developing.md).

The factory firmware runs a stopped chamber's fan for 5 more seconds. Starting the chamber again in that
time left the countdown going, so the fan went off with the heater on. "factory" shows that fault on the
build without our commands; the others check firmware/fan_fix.py on the full build.
"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build                                    # finds our other folders and builds the images
import plant
import dryer_control as uc
import test_commands as tm
import test_concurrent as tc
import test_status as tu
from harness import Board

class Rig(tm.Rig):
    """Checks the fan pin and the heater's power every 100 ms."""
    def __init__(self, name='full'):
        self.b = Board(build.image(name), 24, 24, 35, 55); self.d = self.b.d
        self.p = plant.Plant(self.b); self.p.L = tc.GentleChamber(); self.p.R = tc.GentleChamber()
        self.log = []; self.e_seen = False; self.both_on = 0; self.samples = 0; self.peak_heater = [24.0, 24.0]
        self.tx = bytearray()
        self.d.periph_write[tu.USART0_DATA] = lambda v: self.tx.append(v & 0xFF)
        self.b.run(4000)
    def fan(self, c): return self.d.gpb.octl >> c & 1
    def power(self, c): return self.chamber(c).duty > 0
    def go(self, c, on, how):
        if how == 'command': assert self.cmd('LR'[c], 'S', int(on)) == ('OK', int(on)), (c, on)
        else: self.start(c)                     # a long press, for start and for stop
        assert bool(self.d.u8(uc.RUN + c)) == on, (how, c, on)
    def bare(self, c, ms):
        """Runs on; how long the heater had power with the fan off, in ms."""
        n = 0
        for _ in range(ms // 100):
            self.run(100, 100); n += 100 * (self.power(c) and not self.fan(c))
        return n
    def off_after(self, c):
        """Seconds until the fan stops."""
        for i in range(150):
            if not self.fan(c): return i / 10
            self.run(100, 100)
        return None

def restart(r, c, how, wait, first=20000, watch=30000):
    r.go(c, True, how); assert r.bare(c, first) == 0 and r.fan(c) and r.power(c), "first start"
    r.go(c, False, how); r.run(wait, 100)
    r.go(c, True, how); return r.bare(c, watch)

def t_factory():
    """The fault itself, on both sides, so the other tests are known to be able to see it."""
    out = []
    for c in (0, 1):
        r = Rig('status'); r.set_temp(c, 80)
        bare = restart(r, c, 'panel', 500)
        assert bare > 10000, f"side {c}: the fault did not show ({bare} ms)"
        out.append(f"{'LR'[c]} {bare / 1000:.0f} s")
    return ["factory fault: restarted at once, 30 s watched, heater on with the fan off: " + ", ".join(out)]

def _restarts(c, how):
    r = Rig(); r.set_temp(c, 80)
    for wait in (0, 1000, 2500, 4000, 7000):
        bare = restart(r, c, how, wait, 8000, 12000)
        assert bare == 0 and r.fan(c), (c, how, wait, bare)
        r.go(c, False, how); r.run(8000, 100)
    assert not r.e_seen
    return [f"restart {'LR'[c]}: 0 to 7 s after a stop, by {how}: never heats without its fan"]

def t_restart_l_command(): return _restarts(0, 'command')
def t_restart_r_command(): return _restarts(1, 'command')
def t_restart_l_panel(): return _restarts(0, 'panel')
def t_restart_r_panel(): return _restarts(1, 'panel')

def t_double():
    """Off, on, off, on in quick succession, then a normal stop."""
    for c in (0, 1):
        r = Rig(); r.set_temp(c, 80); r.go(c, True, 'command'); r.run(10000, 100)
        for _ in range(3): r.go(c, False, 'command'); r.run(700, 100); r.go(c, True, 'command'); r.run(700, 100)
        assert r.bare(c, 20000) == 0
        r.go(c, False, 'command'); t = r.off_after(c)
        assert t is not None and 3.5 <= t <= 5.5, t
        r.run(20000, 100); assert not r.fan(c) and not r.power(c)
    return ["double: three quick stops and starts keep the fan on; the last stop still ends it after about 5 s"]

def t_stop():
    """A normal stop is as before: about 5 s more, then off, and it stays off."""
    out = []
    for name in ('status', 'full'):
        r = Rig(name)
        for c in (0, 1):
            r.set_temp(c, 80); r.go(c, True, 'panel'); r.run(15000, 100); r.go(c, False, 'panel')
            t = r.off_after(c); assert t is not None and 3.0 <= t <= 5.5, (name, c, t)
            r.run(10000, 100); assert not r.fan(c) and not r.power(c); out.append(t)
    assert max(abs(a - b) for a, b in zip(out[:2], out[2:])) <= 1.0, out
    return [f"stop: fan off after {out[2]:.1f} / {out[3]:.1f} s (L / R), without the fix {out[0]:.1f} / {out[1]:.1f} s"]

def t_sides():
    """One side's stop and restart leaves the other alone; the other's countdown still ends."""
    r = Rig(); r.set_temp(0, 80); r.set_temp(1, 70)
    r.go(0, True, 'command'); r.go(1, True, 'command'); r.run(15000, 100)
    r.go(0, False, 'command'); r.go(1, False, 'command'); r.run(1000, 100); r.go(1, True, 'command')
    assert r.off_after(0) is not None and r.bare(1, 20000) == 0 and r.fan(1) and not r.fan(0)
    r.go(0, True, 'command'); r.run(5000, 100); r.go(1, False, 'command')
    assert r.off_after(1) is not None and r.bare(0, 10000) == 0 and r.fan(0)
    return ["sides: each fan follows its own chamber, also when both stop and one restarts"]

def t_timer():
    """The time running out still stops the heater, then the fan."""
    r = Rig()
    for c in (0, 1):
        r.set_temp(c, 80); r.go(c, True, 'command'); r.run(10000, 100)
        r.d.mu.mem_write(tc.CNT[c], (3).to_bytes(4, 'little')); r.run(4500, 100)
        assert not r.power(c) and r.off_after(c) is not None; r.run(10000, 100); assert not r.fan(c)
    return ["timer: when the time runs out the fan still goes off a few seconds after the heater"]

SCEN = {n[2:]: f for n, f in list(globals().items()) if n.startswith('t_')}

if __name__ == '__main__':
    for n in sys.argv[1:] or list(SCEN):
        for line in SCEN[n](): print(line)
        sys.stdout.flush()
    print("ALL PASSED")
