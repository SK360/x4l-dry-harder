# X4L: Dry Harder - per-chamber heater limit: emulation tests
"""python test_heater_limit.py [scenario names]      Needs DRYER_BACKUP (see docs/developing.md).

Builds the command image with the heater limit (dryer_control.apply(..., hl=True)) on top of the
status image (FP_STATUS_IMAGE=<file> for the one on your dryer) and checks:
  powerup    an image built with power-up limits limits from the start, with no command
  cold       cold start on a heater fitted to the live run: holds without cycling (v3.1 cycled)
  bump       raising a limit while holding gives no power kick (v3 restarted the ceiling at W)
  cmd        the C command: replies, range checks, works with a menu open, FPX shows hl=L,R
  unchanged  with no limit set, heater outputs and temperatures match the image without the
             feature over a 20-minute two-chamber session at 100 C
  hold       a limit holds the heater just under it, the other chamber is untouched, no E code
  cutoff     a chamber whose heater has a thermal cutoff (opens 116 C, closes 97 C): without a
             limit it cycles; with 112 C it never trips and the chamber air is steadier
  low        a limit too low to reach the target (95 C at 100 C): what the firmware does
  safe       stopping a chamber leaves its heater off; clearing the limit gives full power back
"""
import os, statistics, struct, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build                                    # finds our other folders and builds the images
import plant
import dryer_control as uc
import test_status as tu
import test_concurrent as tc
import test_commands as tx
from harness import Board

CV = (0x40012C38, 0x40012C3C)
HEAT_T = 0x200001CE

class CutChamber(tc.GentleChamber):
    """GentleChamber with an auto-resetting thermal cutoff on the heater."""
    def __init__(self, trip=116.0, reset=97.0):
        super().__init__(); self.trip, self.reset, self.open, self.trips = trip, reset, False, 0
    def step(self, dt):
        if self.open and self.heater <= self.reset: self.open = False
        elif not self.open and self.heater >= self.trip: self.open = True; self.trips += 1
        if self.open: self.duty = 0.0
        super().step(dt)

class LagChamber(tc.GentleChamber):
    """Heater as measured on the dryer (10 Dec 2026): the element heats ~1.2 C/s at full power and loses
    ~0.022 /s to the air; the heater thermistor reads it ~10 s late (8 s dead time + 2 s lag). This model
    reproduces the real ~46 s, +-4 C swing of the v2 limiter at a 112 C limit."""
    def __init__(self, a=1.2, b=0.022, dead=8.0, tau=2.0):
        super().__init__(); self.a, self.b, self.dead, self.tau = a, b, dead, tau
        self.E = self.heater; self.q = []
    def step(self, dt):
        self.E += dt * (self.a * self.duty - self.b * (self.E - self.air))
        self.air += dt * (0.0215 * (self.E - self.air) - 0.010 * (self.air - self.amb))
        self.q.append(self.E); n = max(1, int(self.dead / dt))
        Ed = self.q[-n] if len(self.q) >= n else self.q[0]
        self.q = self.q[-n:]
        self.heater += dt * (Ed - self.heater) / self.tau
        self.sens += dt * (self.air - self.sens) / 8.0
        self.max_air = max(self.max_air, self.air)

class FitChamber(LagChamber):
    """Heater fitted to the live cold start of 11 Dec 2026 (left chamber, v3.1, 6-31 min): it heats
    1.4 C/s at full power, less as it gets hotter (PTC, -11 %/C above 111 C), loses 0.012 /s to the air,
    and the thermistor reads it ~13 s late. With the v3.1 controller this cycles about +-2 C, as seen live."""
    def __init__(self):
        super().__init__(a=1.4, b=0.012, dead=12.75, tau=0.88)
    def step(self, dt):
        a0 = self.a; self.a = a0 * max(0.3, 1 - 0.1113 * (self.E - 111))
        super().step(dt); self.a = a0

class Rig(tx.Rig):
    def __init__(self, hl=True, left=None, right=None, image=None):
        self.b = Board(image or uc.apply(tx.status_image(), hl=hl), 24, 24, 35, 55); self.d = self.b.d
        self.b.fine = True       # heater readings in 0.1 C steps, as on the dryer
        self.p = plant.Plant(self.b)
        self.p.L = left or tc.GentleChamber(); self.p.R = right or tc.GentleChamber()
        self.log = []; self.e_seen = False; self.both_on = 0; self.samples = 0; self.peak_heater = [24.0, 24.0]
        self.tx = bytearray()
        self.d.periph_write[tu.USART0_DATA] = lambda v: self.tx.append(v & 0xFF)
        self.b.run(4000)
    def cv(self, c): return self.d.regs.get(CV[c], 0)
    def htr(self, c): return struct.unpack('<h', self.d.mu.mem_read(HEAT_T + 2 * c, 2))[0] / 10
    def running(self, c): return self.d.u8(uc.RUN + c) != 0
    def fpx_hl(self):
        import re
        m = list(re.finditer(rb'FPX [^\r]* hl=(\d+),(\d+)[ \r]', bytes(self.tx)))
        return (int(m[-1].group(1)), int(m[-1].group(2))) if m else None
    def fpx_ht(self):
        import re
        m = list(re.finditer(rb'FPX [^\r]* ht=(\d+),(\d+),(\d+),(\d+),(\d+) hc=(\d+),(\d+)\r\n', bytes(self.tx)))
        return tuple(int(x) for x in m[-1].groups()) if m else None
    def trace(self, secs, every=1):
        """Run secs seconds, sampling once a second: (cvL, cvR, heaterL, heaterR, airL, airR)."""
        out = []
        for i in range(secs):
            self.run(1000)
            if i % every == 0:
                out.append((self.cv(0), self.cv(1), self.p.L.heater, self.p.R.heater, self.p.L.air, self.p.R.air))
        return out

def ok(cond, msg):
    if not cond: raise AssertionError(msg)

def start(r, sides=('L', 'R'), temp=100):
    for s in sides:
        ok(r.cmd(s, 'T', temp) == ('OK', temp), f"{s} temperature")
        ok(r.cmd(s, 'S', 1) == ('OK', 1), f"{s} start")

def t_cmd():
    r = Rig()
    out = []
    ok(r.cmd('L', 'C', 112) == ('OK', 112), "LC112"); ok(r.cmd('R', 'C', 124) == ('OK', 124), "RC124")
    for bad in (50, 94, 136, 999):
        res = r.cmd('L', 'C', bad); ok(res == ('RANGE', 112), f"LC{bad} -> {res}")
    r.b.run(2500); ok(r.fpx_hl() == (112, 124), f"FPX hl {r.fpx_hl()}")
    r.press('set')                                              # a menu is open: other commands say BUSY
    ok(r.cmd('L', 'T', 80)[0] == 'BUSY', "T should be BUSY with a menu open")
    ok(r.cmd('R', 'C', 0) == ('OK', 0), "RC0 with a menu open")
    r.b.run(6000); r.b.run(2500); ok(r.fpx_hl() == (112, 0), f"FPX hl {r.fpx_hl()}")
    ok(r.cmd('L', 'C', 95) == ('OK', 95) and r.cmd('L', 'C', 135) == ('OK', 135), "range ends")
    out.append("C command: OK at 0/95/112/124/135, RANGE at 50/94/136/999 (value = the limit kept), "
               "accepted with a menu open (T said BUSY), FPX hl= follows")
    return out

def t_tune():
    r = Rig()
    r.b.run(2500)
    ok(r.fpx_ht() == (20, 2, 60, 5, 20, 100, 100), f"defaults in FPX: {r.fpx_ht()}")
    ok(r.fpx_hl() == (0, 0), f"default build starts with no limit: {r.fpx_hl()}")
    for side, L, n, want in (('L', 'O', 15, ('OK', 15)), ('R', 'K', 12, ('OK', 12)), ('L', 'I', 0, ('OK', 0)),
                             ('R', 'D', 6, ('OK', 6)), ('L', 'W', 55, ('OK', 55)), ('L', 'K', 51, ('RANGE', 12)),
                             ('R', 'D', 31, ('RANGE', 6)), ('L', 'O', 101, ('RANGE', 15)), ('R', 'I', 255, ('OK', 255))):
        res = r.cmd(side, L, n); ok(res == want, f"{side}{L}{n} -> {res}, want {want}")
    r.press('set')
    ok(r.cmd('L', 'W', 40) == ('OK', 40), "tuning with a menu open")
    r.b.run(6000); r.b.run(2500)
    ok(r.fpx_ht() == (15, 12, 255, 6, 40, 100, 100), f"FPX after tuning: {r.fpx_ht()}")
    return ["tuning commands O/K/I/D/W: defaults 20,2,60,5,20 reported in FPX ht=, set from either side, "
            "RANGE keeps the old value, accepted with a menu open, hc=100 while no limit is set"]

def t_lag():
    """Lagged heater (as measured): left limit 112, both chambers at 100 C, 25 min."""
    out = []; res = {}
    for name, img in (('v3', None),):
        r = Rig(left=LagChamber(), right=LagChamber(), image=img)
        ok(r.cmd('L', 'C', 112) == ('OK', 112), "LC112"); start(r)
        t = r.trace(1500)
        late = t[600:]
        h = [x[2] for x in late]; air = [x[4] for x in late]; pw = [x[0] / 8 for x in late]
        first = max(x[2] for x in t[:600])
        res[name] = dict(lo=min(h), hi=max(h), mean=statistics.mean(h), sd=statistics.pstdev(h), first=first,
                         air=statistics.mean(air), pw=statistics.mean(pw), run=r.running(0), e=r.e_seen,
                         ht=r.fpx_ht() if name == 'v3' else None)
        out.append(f"{name}: left heater, last 15 min {min(h):.1f}-{max(h):.1f} C (mean {statistics.mean(h):.1f}, sd "
                   f"{statistics.pstdev(h):.2f}), first peak {first:.1f}; power {statistics.mean(pw):.0f}%, air "
                   f"{statistics.mean(air):.1f} C; still drying {r.running(0)}, E code {r.e_seen}")
    b = res['v3']
    ok(b['hi'] <= 112.5, f"v3 settled peak {b['hi']:.2f} over 112.5")
    ok(b['hi'] - b['lo'] <= 3.0, f"v3 swing {b['hi'] - b['lo']:.1f} C")
    ok(b['run'] and not b['e'], "v3 stopped or E code")
    return out

def t_unchanged():
    """No limit set: the limit code runs on every heater output (and every 100 ms) but must never
    change a value. Watched directly at the instruction level; temperatures are also compared with
    the image without the feature (the emulator's clock counts instructions, so the extra code
    shifts the firmware's timing very slightly; that is the only expected difference)."""
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R6
    from keystone import Ks, KS_ARCH_ARM, KS_MODE_THUMB
    names = ('hl_set', 'hl_set_capped', 'hl_one', 'hl_sec')
    ks = Ks(KS_ARCH_ARM, KS_MODE_THUMB)
    asm = uc.asm_text(100, True)
    full = bytes(ks.asm(asm + "\n.align 2\n" + "".join(f".word {n}\n" for n in names), uc.CODE)[0])
    tab = struct.unpack('<4I', full[-16:]); L = {n: v & ~1 for n, v in zip(names, tab)}
    a, b = Rig(hl=False), Rig(hl=True)
    seen = {'set': 0, 'set_changed': 0, 'tick': 0, 'tick_changed': 0}
    pending = {}
    from unicorn.arm_const import UC_ARM_REG_R4
    def hook(mu, addr, size, _):
        if addr == L['hl_set']: pending['v'] = mu.reg_read(UC_ARM_REG_R0)
        elif addr == L['hl_set_capped']:
            seen['set'] += 1; seen['set_changed'] += mu.reg_read(UC_ARM_REG_R0) != pending.get('v')
        elif addr in (L['hl_one'], L['hl_sec']): seen['tick_changed'] += 1
    for addr in L.values(): b.d.mu.hook_add(UC_HOOK_CODE, hook, begin=addr, end=addr)
    for r in (a, b): start(r)
    ta, tb = a.trace(1200), b.trace(1200)
    maxdiff = max(max(abs(p - q) for p, q in zip(x[2:], y[2:])) for x, y in zip(ta, tb))
    ok(seen['set'] > 100, f"hooks not reached: {seen}")
    ok(seen['set_changed'] == 0 and seen['tick_changed'] == 0, f"an output was changed with no limit set: {seen}")
    # With 0.1 C heater readings (fine mode) the firmware's 2 s reading steps land a few instructions
    # apart in the two images, which moves its own heater decisions by a tick: v2 showed 0.75 C here.
    # The instruction-level check above is the real test that the limit code changes nothing.
    ok(maxdiff < 1.0, f"temperatures differ by up to {maxdiff:.3f} C")
    ok(not a.e_seen and not b.e_seen, "E code")
    return [f"no limit set: the limit code saw {seen['set']} heater outputs over 20 min (both chambers at 100 C) "
            f"and changed none, and the 100 ms recalculation never ran; temperatures within {maxdiff:.3f} C of the "
            f"image without the feature (emulator timing only)"]

def t_hold():
    # The baseline sends C0 so both runs send the same commands at the same moments: a run without
    # the extra command starts its chambers a fraction of a second out of phase (seen as up to 3 C
    # of heater difference while heating fast), which would hide what the limit itself does.
    base = Rig(); ok(base.cmd('L', 'C', 0) == ('OK', 0), "LC0"); start(base); tb = base.trace(1500)
    r = Rig(); ok(r.cmd('L', 'C', 112) == ('OK', 112), "LC112"); start(r); t = r.trace(1500)
    peakL = max(x[2] for x in t); peakL0 = max(x[2] for x in tb)
    late = t[900:]
    airL = [x[4] for x in late]
    ok(peakL <= 112.6, f"left heater peaked {peakL:.2f} C with a 112 C limit")
    rdiff = max(max(abs(x[3] - y[3]), abs(x[5] - y[5])) for x, y in zip(t, tb))   # right heater / air
    ok(rdiff < 0.05, f"right chamber's temperatures differ by up to {rdiff:.3f} C")
    ok(r.running(0) and r.running(1) and not r.e_seen, "a chamber stopped or an E code appeared")
    ok(r.cv(0) > 0, "left heater off at the end")
    htrL = [x[2] for x in late]
    ok(min(htrL) >= 105.0, f"left heater sagged to {min(htrL):.1f} C under a 112 C limit (power not coming back)")
    return [f"left limit 112 C: heater peak {peakL:.1f} C (no limit: {peakL0:.1f} C); right chamber's temperatures "
            f"within {rdiff:.3f} C of the run without a limit; no E code, both still drying after 25 min",
            f"left heater, last 10 min: {min(htrL):.1f} - {max(htrL):.1f} C; "
            f"left air, last 10 min: {min(airL):.1f} - {max(airL):.1f} C (mean {statistics.mean(airL):.1f}); "
            f"no limit: {min(x[4] for x in tb[900:]):.1f} - {max(x[4] for x in tb[900:]):.1f} C"]

def t_cutoff():
    out = []
    res = {}
    for lim in (0, 112):
        r = Rig(left=CutChamber())
        if lim: ok(r.cmd('L', 'C', lim) == ('OK', lim), "LC")
        start(r, ('L',))
        t = r.trace(1800)
        late = [x[4] for x in t[900:]]
        res[lim] = (r.p.L.trips, min(late), max(late), statistics.mean(late), r.running(0), r.e_seen)
    n0, n1 = res[0][0], res[112][0]
    ok(n0 >= 3, f"model cutoff should cycle without a limit, tripped {n0}x")
    ok(n1 == 0, f"cutoff tripped {n1}x with a 112 C limit")
    ok(res[112][4] and not res[112][5], "limited chamber stopped or showed an E code")
    for lim in (0, 112):
        n, lo, hi, m, run, e = res[lim]
        out.append(f"cutoff at 116/97 C, limit {lim or 'none'}: {n} trips in 30 min; air last 15 min "
                   f"{lo:.1f} - {hi:.1f} C (swing {hi - lo:.1f}, mean {m:.1f}); still drying {run}, E code {e}")
    return out

def t_low():
    r = Rig(); ok(r.cmd('L', 'C', 95) == ('OK', 95), "LC95"); start(r, ('L',))
    t = r.trace(1800)
    peak = max(x[2] for x in t)
    ok(peak <= 95.6, f"heater peaked {peak:.2f} with a 95 C limit")
    air = [x[4] for x in t[1200:]]
    return [f"limit 95 C at a 100 C setting: heater peak {peak:.1f} C, air last 10 min {min(air):.1f} - {max(air):.1f} C, "
            f"still drying {r.running(0)}, E code {r.e_seen}"]

def t_safe():
    r = Rig(); ok(r.cmd('L', 'C', 110) == ('OK', 110), "LC110"); start(r, ('L',))
    r.trace(300)
    ok(r.cmd('L', 'S', 0) == ('OK', 0), "stop")
    t = r.trace(60)
    ok(all(x[0] == 0 for x in t[2:]), "left heater came back on after stop")
    start(r, ('L',)); r.trace(240)
    capped = r.cv(0)
    ok(r.cmd('L', 'C', 0) == ('OK', 0), "LC0")
    t = r.trace(60)
    ok(max(x[2] for x in t) > 112 or max(x[0] for x in t) > capped, "power did not come back after clearing the limit")
    return [f"stop with a limit set: heater stays off; limit cleared while drying: output rises past the old cap "
            f"(was {capped}/800, max after {max(x[0] for x in t)}/800, heater up to {max(x[2] for x in t):.1f} C)"]

def t_powerup():
    """An image built with power-up limits starts limiting with no command at all."""
    img = uc.apply(tx.status_image(), hl=True, limits=(116, 124))
    r = Rig(left=LagChamber(), right=LagChamber(), image=img)
    r.b.run(2500)
    ok(r.fpx_hl() == (116, 124), f"power-up limits in FPX: {r.fpx_hl()}")
    ok(r.fpx_ht() == (20, 2, 60, 5, 20, 100, 100), f"power-up tuning: {r.fpx_ht()}")
    start(r)
    t = r.trace(1500)
    pL, pR = max(x[2] for x in t), max(x[3] for x in t)
    late = t[600:]
    hL = [x[2] for x in late]; hR = [x[3] for x in late]
    ok(pL <= 116.0 and pR <= 124.0, f"peaks {pL:.1f} / {pR:.1f} over the power-up limits")
    ok(r.running(0) and r.running(1) and not r.e_seen, "a chamber stopped or an E code appeared")
    ok(r.cmd('L', 'C', 0) == ('OK', 0), "the power-up limit can still be cleared"); r.b.run(2500)
    ok(r.fpx_hl() == (0, 124), f"after LC0: {r.fpx_hl()}")
    return [f"built with limits 116/124 and no command sent: FPX hl=116,124 ht=20,2,60,5,20 from power-up; "
            f"lagged heaters peak {pL:.1f} / {pR:.1f} C, last 15 min left {min(hL):.1f}-{max(hL):.1f}, right "
            f"{min(hR):.1f}-{max(hR):.1f} C; LC0 still clears it"]

def t_bump():
    """Raising a limit while holding (114 -> 116, as done live on 11 Dec): the ceiling carries on from
    where it was instead of restarting at the start power W. Start power set to 40 % so a restart shows."""
    out = []; res = {}
    for name, img in (('v3.1', None),):
        r = Rig(left=LagChamber(), right=LagChamber(), image=img)
        for L, v in (('O', 20), ('K', 2), ('I', 60), ('D', 5), ('W', 40)):
            ok(r.cmd('L', L, v) == ('OK', v), f"{L}{v}")
        ok(r.cmd('L', 'C', 114) == ('OK', 114), "LC114"); start(r)
        r.trace(900)
        before = r.cv(0) / 8
        ok(r.cmd('L', 'C', 116) == ('OK', 116), "LC116")
        t = r.trace(600)
        first = [x[0] / 8 for x in t[:20]]
        jump = max(abs(p - before) for p in first)
        h = [x[2] for x in t]; late = h[300:]
        res[name] = (jump, max(h))
        out.append(f"{name}: power {before:.0f}% before the bump, up to {jump:.0f} points away in the next 20 s; "
                   f"heater peak after {max(h):.1f} C, last 5 min {min(late):.1f}-{max(late):.1f} C "
                   f"(mean {statistics.mean(late):.1f}); still drying {r.running(0)}, E code {r.e_seen}")
    ok(res['v3.1'][0] <= 5, f"v3.1 power jumped {res['v3.1'][0]:.0f} points on a limit change")
    ok(res['v3.1'][1] <= 115.5, f"v3.1 peaked {res['v3.1'][1]:.1f} after the bump to 116")
    return out

def t_cold():
    """Cold start with the heater fitted to the live run (limit 116, aim offset 2.0, both chambers at
    100 C, 31 min). An earlier version (v3.1) cycled live; this build must hold."""
    out = []; res = {}
    for name, img in (('v3.2', uc.apply(tx.status_image(), hl=True, limits=(116, 124))),):
        r = Rig(left=FitChamber(), right=FitChamber(), image=img)
        start(r)
        t = r.trace(1860)
        late = t[660:]
        h = [x[2] for x in late]; pw = [x[0] / 8 for x in late]
        res[name] = (max(h) - min(h), max(x[2] for x in t), r.running(0) and not r.e_seen)
        out.append(f"{name}: left heater 11-31 min {min(h):.1f}-{max(h):.1f} C (sd {statistics.pstdev(h):.2f}), "
                   f"peak {max(x[2] for x in t):.1f}; power {min(pw):.0f}-{max(pw):.0f}%; still drying {r.running(0)}, "
                   f"E code {r.e_seen}")
    ok(res['v3.2'][0] <= 1.5, f"v3.2 swing {res['v3.2'][0]:.1f} C")
    ok(res['v3.2'][1] <= 116.0, f"v3.2 peak {res['v3.2'][1]:.1f}")
    ok(res['v3.2'][2], "v3.2 stopped or E code")
    return out

TESTS = [('cmd', t_cmd), ('cold', t_cold), ('powerup', t_powerup), ('bump', t_bump), ('tune', t_tune), ('lag', t_lag), ('unchanged', t_unchanged), ('hold', t_hold), ('cutoff', t_cutoff), ('low', t_low), ('safe', t_safe)]

if __name__ == '__main__':
    want = sys.argv[1:] or [n for n, _ in TESTS]
    fails = 0
    for name, fn in TESTS:
        if name not in want: continue
        t0 = time.time()
        try:
            lines = fn(); print(f"PASS {name} ({time.time() - t0:.0f}s)")
            for l in lines: print("   ", l)
        except Exception as e:
            fails += 1; print(f"FAIL {name}: {e!r}")
    print("all passed" if not fails else f"{fails} failed")
    sys.exit(1 if fails else 0)
