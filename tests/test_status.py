# X4L: Dry Harder - status output on USART0: emulation tests
"""python test_status.py [values fahrenheit alwayson unchanged]     Needs DFK_FACTORY (see docs/developing.md).

Runs the kit's on-screen build (Extra Crispy) with dryer_status.py added, records every byte the
firmware writes to USART0's data register, and checks the status lines against the thermal model,
the firmware's own state and the display. Times are emulated seconds of a faster-than-real model.
"""
import os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build                                    # finds the kit's modules and builds the images
import mkimg, percal, setmax, plant
import dryer_status as us
import test_concurrent as tc
from harness import Board
from tools_t import ch, temp_field
tc.KIND = 'oscal'      # test_concurrent's helpers read the Always On flag from the on-screen build's RAM

USART0_DATA = 0x40013804
LINE = re.compile(rb'FP ([LR]) run=(-?\d+) pwm=(-?\d+) t=(-?\d+) rh=(-?\d+) set=(-?\d+) htr=(-?\d+) rem=(-?\d+) ao=(-?\d+)\r\n')
KEYS = ('run', 'pwm', 't', 'rh', 'set', 'htr', 'rem', 'ao')

def image(maxc=100, status=True):
    img = bytearray(mkimg.oscal(mkimg.base_from_percal(percal.read_values())))
    if maxc != 90: setmax.apply(img, maxc)
    return us.apply(img) if status else bytes(img)

class Rig(tc.Rig):
    def __init__(self, status=True, rhL=35, rhR=55):
        self.b = Board(image(100, status), 24, 24, rhL, rhR); self.d = self.b.d
        self.p = plant.Plant(self.b); self.p.L = tc.GentleChamber(); self.p.R = tc.GentleChamber()
        self.log = []; self.e_seen = False; self.both_on = 0; self.samples = 0; self.peak_heater = [24.0, 24.0]
        self.tx = bytearray()
        self.d.periph_write[USART0_DATA] = lambda v: self.tx.append(v & 0xFF)
        self.b.run(4000)
    def lines(self, since=0):
        out = []
        for m in LINE.finditer(bytes(self.tx[since:])):
            out.append((m.group(1).decode(), dict(zip(KEYS, map(int, m.groups()[1:])))))
        return out
    def last(self, side):
        for s, v in reversed(self.lines()):
            if s == side: return v

def fwT(d, c): return d.f32(d.u32(0x2000013C + 4 * c) + 0x2C)
def fwRH(d, c): return d.f32(d.u32(0x2000013C + 4 * c) + 0x30)
def ok(cond, msg):
    assert cond, msg

def t_values():
    r = Rig()
    r.set_temp(0, 100); r.set_temp(1, 60)
    r.start(0)
    n0 = len(r.tx); t0 = r.d.ms
    r.run(120000)
    secs = (r.d.ms - t0) / 1000
    lines = r.lines(n0)
    nL = sum(1 for s, _ in lines if s == 'L'); nR = sum(1 for s, _ in lines if s == 'R')
    ok(abs(nL - secs / 2) <= 2 and nL == nR, f"expected ~{secs/2:.0f} lines per side in {secs:.0f} s, got L {nL} R {nR}")
    L, R = r.last('L'), r.last('R')
    duty = [r.d.regs.get(0x40012C38 + 4 * c, 0) for c in (0, 1)]
    run = [r.d.u8(r.d.u32(0x200001BC) + 0x5C + c) for c in (0, 1)]
    ok(L['run'] == 1 and R['run'] == 0 and run == [1, 0], (L, R, run))
    ok(L['set'] == 100 and R['set'] == 60, (L['set'], R['set']))
    ok(abs(L['t'] - round((fwT(r.d, 0) + 2) * 10)) <= 15, (L['t'], fwT(r.d, 0)))     # 2 s old at most
    ok(abs(R['t'] - round((fwT(r.d, 1) + 2) * 10)) <= 5, (R['t'], fwT(r.d, 1)))
    ok(L['rh'] == round(fwRH(r.d, 0)) and R['rh'] == round(fwRH(r.d, 1)), (L['rh'], R['rh'], fwRH(r.d, 0), fwRH(r.d, 1)))
    ok(abs(L['htr'] / 10 - r.p.L.heater) < 25 and abs(R['htr'] / 10 - r.p.R.heater) < 2, (L['htr'], r.p.L.heater))
    ok(0 <= L['pwm'] <= 100 and R['pwm'] == 0, (L['pwm'], R['pwm']))
    pwms = [v['pwm'] for s, v in lines if s == 'L']
    ok(max(pwms) == 100, f"left never showed full power while warming up: {pwms[:10]}")
    rems = [v['rem'] for s, v in lines if s == 'L']
    ok(all(a >= b for a, b in zip(rems, rems[1:])) and rems[0] - rems[-1] >= secs - 6, f"left time not counting down: {rems[:3]} .. {rems[-3:]}")
    ok(R['rem'] == r.cnt(1), (R['rem'], r.cnt(1)))
    # the display: select each chamber, let the menu close, compare its temperature with t
    shown = {}
    for c, side in ((0, 'L'), (1, 'R')):
        r.select(c); r.run(8000)
        shown[side] = (temp_field(r.b.lcd), r.last(side)['t'])
    ok(all(isinstance(d, int) and abs(d * 10 - t) <= 15 for d, t in shown.values()), f"display vs t: {shown}")
    print(f"values: {nL} lines per side in {secs:.0f} s (one every 2 s); left running {L['set']} C, "
          f"right idle at {R['set']} C; pwm {min(pwms)}-{max(pwms)} %; display vs t: "
          + ", ".join(f"{s} shows {d}, t={t/10:.1f}" for s, (d, t) in shown.items()))
    print("  last lines:")
    for s, v in r.lines()[-2:]: print("   FP", s, " ".join(f"{k}={v[k]}" for k in KEYS))
    return r

def t_fahrenheit():
    r = Rig()
    r.d.mu.mem_write(tc.UNIT, b'\x01'); r.run(1000)
    r.set_temp(0, 203); r.set_temp(1, 140)
    r.run(4000)
    L, R = r.last('L'), r.last('R')
    ok(L['set'] == 95 and R['set'] == 60, (L['set'], R['set']))
    print(f"fahrenheit: dryer set to 203 F / 140 F, status says set={L['set']} / {R['set']} (C)")

def t_alwayson():
    r = Rig()
    r.set_temp(1, 60); r.always_on(1); r.start(1); r.run(30000)
    R = r.last('R')
    ok(R['ao'] == 1 and R['run'] == 1 and R['rem'] == 0x2A300, R)
    ok(r.last('L')['ao'] == 0, r.last('L'))
    print(f"always on: right ao={R['ao']} run={R['run']} rem={R['rem']} (48 h held); left ao=0")

def t_unchanged():
    """Heating with and without the patch: same heater power, temperatures and display.
    (The emulator's clock counts instructions, so the patch's extra work shifts time by a few ms.)"""
    tr = []
    for status in (False, True):
        r = Rig(status)
        r.set_temp(0, 100); r.set_temp(1, 70); r.start(0); r.start(1)
        t = []
        for s in range(240):
            r.b.run(1000)
            t.append((r.p.L.air, r.p.R.air, r.p.L.heater, r.p.R.heater, r.p.L.duty, r.p.R.duty, bytes(r.b.lcd)))
        tr.append((t, r.e_seen))
    (a, ea), (b, eb) = tr
    dair = max(max(abs(x[0] - y[0]), abs(x[1] - y[1])) for x, y in zip(a, b))
    dhtr = max(max(abs(x[2] - y[2]), abs(x[3] - y[3])) for x, y in zip(a, b))
    lcd_same = sum(x[6] == y[6] for x, y in zip(a, b))
    print(f"unchanged: over 240 s heating both chambers, air differs by at most {dair:.2f} C, heater by {dhtr:.2f} C; "
          f"display identical in {lcd_same}/240 samples; E code without/with: {ea}/{eb}")
    ok(dair < 0.5 and dhtr < 3.0 and not ea and not eb, (dair, dhtr, ea, eb))

SCEN = dict(values=t_values, fahrenheit=t_fahrenheit, alwayson=t_alwayson, unchanged=t_unchanged)

if __name__ == '__main__':
    for n in (sys.argv[1:] or SCEN):
        SCEN[n](); sys.stdout.flush()
    print("ALL PASSED")
