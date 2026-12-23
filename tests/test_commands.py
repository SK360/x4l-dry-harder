# X4L: Dry Harder - commands on USART0 RX: emulation tests
"""python test_commands.py [scenario names]      Needs DRYER_BACKUP (see docs/developing.md).

FP_STATUS_IMAGE=<file> tests on top of that status image (e.g. the one on your dryer) instead of
building one. Bytes reach the firmware the way DMA0 channel 4 delivers them: written
into the ring the firmware set up, with the channel's count going down.

Every command is checked against the same change made with the touch keys on a second emulated
dryer: the settings record, the per-chamber settings, the countdown, the run state and the
Always On flags must come out identical.
"""
import os, random, re, struct, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build                                    # finds our other folders and builds the images
import plant
import dryer_control as uc
import test_status as tu
import test_concurrent as tc
from harness import Board

DMA_CTL, DMA_CNT, DMA_MADDR = 0x40020058, 0x4002005C, 0x40020064
REPLY = re.compile(rb'FPR ([LR])([A-Z])(\d+) ([A-Z]+) (-?\d+)\r\n')
FPX = re.compile(rb'FPX mat=(\d+),(\d+) tset=(\d+),(\d+) unit=(\d+)\r\n')
STATE = [(0x20000748, 11), (0x2000055E, 4), (0x20000540, 8), (0x20000550, 2), (uc.AOF, 2)]
FLASH_REC = 0x0801F800

def status_image():
    p = os.environ.get('FP_STATUS_IMAGE')
    return open(p, 'rb').read() if p else tu.image(100, True)

def image(ctl=True):
    s = status_image()
    return uc.apply(s) if ctl else s

class Rig(tu.Rig):
    def __init__(self, ctl=True, rhL=35, rhR=55):
        self.b = Board(image(ctl), 24, 24, rhL, rhR); self.d = self.b.d
        self.p = plant.Plant(self.b); self.p.L = tc.GentleChamber(); self.p.R = tc.GentleChamber()
        self.log = []; self.e_seen = False; self.both_on = 0; self.samples = 0; self.peak_heater = [24.0, 24.0]
        self.tx = bytearray()
        self.d.periph_write[tu.USART0_DATA] = lambda v: self.tx.append(v & 0xFF)
        self.b.run(4000)
    def send(self, data):
        regs = self.d.regs
        if not regs.get(DMA_CTL, 0) & 1: return False
        base = regs[DMA_MADDR]
        for x in data:
            cnt = regs[DMA_CNT]
            self.d.mu.mem_write(base + (uc.RXLEN - cnt), bytes([x]))
            regs[DMA_CNT] = cnt - 1 if cnt > 1 else uc.RXLEN
        return True
    def cmd(self, side, letter, n, wait=400):
        n0 = len(self.tx)
        assert self.send(uc.frame(side, letter, n)), "receiver not set up"
        self.b.run(wait)
        rs = [(m.group(1).decode() + m.group(2).decode() + m.group(3).decode(), m.group(4).decode(), int(m.group(5)))
              for m in REPLY.finditer(bytes(self.tx[n0:]))]
        assert len(rs) == 1, f"expected one reply to {side}{letter}{n}, got {rs}"
        assert rs[0][0] == f"{side}{letter}{n}", rs
        return rs[0][1], rs[0][2]
    def state(self):
        return b''.join(bytes(self.d.mu.mem_read(a, n)) for a, n in STATE)
    def replies(self):
        return list(REPLY.finditer(bytes(self.tx)))
    def flash_rec(self):
        return bytes(self.d.mu.mem_read(FLASH_REC, 16))
    def press_time(self, c, n_down=0, n_up=0):
        self.time_edit(c)
        for _ in range(n_down): self.press('down', hold=60, gap=160)
        for _ in range(n_up): self.press('up', hold=60, gap=160)
        self.run(16000)
    def set_time(self, c, halfhours):
        self.time_edit(c)
        for _ in range(200):
            v = self.cnt(c)
            if v == halfhours * 1800: break
            self.press('up' if v < halfhours * 1800 else 'down', hold=60, gap=160)
        assert self.cnt(c) == halfhours * 1800
        self.run(16000)
    def set_material(self, c, idx):
        self.select(c); self.press('set'); self.press('set'); self.press('set')
        for _ in range(12):
            if self.d.u8(0x2000074C + 5 * c) == idx: break
            self.press('down', hold=60, gap=160)
        assert self.d.u8(0x2000074C + 5 * c) == idx
        self.run(16000)
    def stop(self, c):
        self.start(c)

def ok(cond, msg):
    assert cond, msg

def same(a, b, what, skip=()):
    ok(a.state() == b.state(), f"{what}: command and panel differ\n cmd   {a.state().hex()}\n panel {b.state().hex()}")
    fa, fb = a.flash_rec()[:12], b.flash_rec()[:12]
    ok(all(fa[i] == fb[i] for i in range(12) if i not in skip),
       f"{what}: saved record differs\n cmd   {a.flash_rec().hex()}\n panel {b.flash_rec().hex()}")

def t_temperature():
    a, b = Rig(), Rig()
    ok(a.cmd('L', 'T', 85) == ('OK', 85), "L T85")
    b.set_temp(0, 85)
    ok(a.cmd('R', 'T', 47) == ('OK', 47), "R T47")
    b.set_temp(1, 47)
    a.run(1000); b.run(1000)
    same(a, b, "temperature L 85, R 47")
    ok(a.cmd('L', 'T', 39) == ('RANGE', 0) and a.cmd('L', 'T', 101) == ('RANGE', 0), "out of range accepted")
    ok(a.cmd('R', 'T', 100) == ('OK', 100) and a.cmd('R', 'T', 40) == ('OK', 40), "ends of range")
    ok(a.setting(0) == 85 and a.setting(1) == 40, (a.setting(0), a.setting(1)))
    return ["temperature: L 85 / R 47 identical to the panel (RAM and saved record); 39 and 101 refused; 40 and 100 accepted"]

def t_fahrenheit():
    a, b = Rig(), Rig()
    for r in (a, b): r.d.mu.mem_write(tu.tc.UNIT, b'\x01'); r.run(1000)
    ok(a.cmd('L', 'T', 85) == ('OK', 85), "F: L T85")
    b.set_temp(0, 185)
    a.run(1000); b.run(1000)
    same(a, b, "Fahrenheit L 85 C / 185 F")
    res = a.cmd('R', 'T', 100)
    return [f"Fahrenheit: L 85 C stored as {a.setting(0)} F, identical to the panel; R 100 C -> {res} "
            f"(F mode's own ceiling, {a.setting(1)} F)"]

def t_time():
    a, b = Rig(), Rig()
    ok(a.cmd('L', 'H', 12) == ('OK', 12), "L H12")
    b.set_time(0, 12)
    ok(a.cmd('R', 'H', 1) == ('OK', 1), "R H1")
    b.set_time(1, 1)
    a.run(1000); b.run(1000)
    same(a, b, "time L 6 h, R 0.5 h")
    ok(a.cmd('L', 'H', 0) == ('RANGE', 0) and a.cmd('L', 'H', 97) == ('RANGE', 0), "time range")
    ok(a.cmd('L', 'H', 96) == ('OK', 96) and a.cnt(0) == 172800, a.cnt(0))
    # while drying: shorten and lengthen the countdown
    ok(a.cmd('R', 'S', 1) == ('OK', 1), "start R"); a.run(5000)
    ok(a.cmd('R', 'H', 8) == ('OK', 8) and a.cnt(1) == 14400, a.cnt(1))
    a.run(3000)
    ok(a.cmd('R', 'H', 3) == ('OK', 3) and 5390 <= a.cnt(1) <= 5400, a.cnt(1))
    ok(a.d.u8(uc.RUN + 1) != 0, "right stopped by a time change")
    return ["time: L 6 h / R 0.5 h identical to the panel; 0 and 97 refused; 48 h; changed to 4 h and 1.5 h while drying, kept drying"]

def t_alwayson():
    a, b = Rig(), Rig()
    for r in (a, b): r.set_temp(1, 60)
    ok(a.cmd('R', 'A', 1) == ('OK', 1), "R A1")
    b.always_on(1)
    a.run(1000); b.run(1000)
    # The panel's last save is the 0.5 h step before Always On; the command saves once at the end,
    # so flash holds 48 h (96), the documented time after a power cut. RAM is identical.
    same(a, b, "Always On right at 60 C", skip=(10,))
    ok(a.flash_rec()[10] == 96, a.flash_rec().hex())
    ok(a.ao(1) == 1 and a.cnt(1) == 172800, (a.ao(1), a.cnt(1)))
    ok(a.cmd('R', 'S', 1) == ('OK', 1), "start"); a.run(30000)
    ok(a.cnt(1) == 172800 and a.ao(1) == 1, "Always On not holding")
    ok(a.cmd('R', 'H', 4) == ('OK', 4) and a.ao(1) == 0 and a.cnt(1) == 7200, (a.ao(1), a.cnt(1)))
    ok(a.cmd('R', 'A', 1) == ('OK', 1) and a.ao(1) == 1 and a.d.u8(uc.RUN + 1) != 0, "back to Always On, still drying")
    ok(a.cmd('R', 'A', 0) == ('OK', 0) and a.ao(1) == 0 and a.cnt(1) == 172800 and a.d.u8(uc.RUN + 1) != 0, (a.ao(1), a.cnt(1)))
    ok(a.cmd('L', 'T', 95) == ('OK', 95), "L T95")
    before = a.state()
    ok(a.cmd('L', 'A', 1) == ('CAP', 0) and a.state() == before, "Always On above 90 C")
    ok(a.cmd('R', 'A', 1) == ('OK', 1) and a.cmd('R', 'T', 95) == ('OK', 95), "raise past cap")
    a.run(2000)
    ok(a.ao(1) == 0, "raising past 90 C kept Always On")
    return ["Always On: identical to the panel at 60 C; holds 48 h while drying; time and A0 leave it without stopping; "
            "refused (CAP, nothing changed) at 95 C; raising to 95 C drops it as on the panel"]

def t_material():
    a, b = Rig(), Rig()
    ok(a.cmd('L', 'M', 3) == ('OK', 3), "L M3")
    b.set_material(0, 3)
    ok(a.cmd('R', 'M', 9) == ('OK', 9), "R M9")
    b.set_material(1, 9)
    a.run(1000); b.run(1000)
    same(a, b, "material L 3, R 9")
    ok(a.cmd('L', 'M', 0) == ('RANGE', 0) and a.cmd('L', 'M', 10) == ('RANGE', 0), "material range")
    n0 = len(a.tx); a.run(2500)
    m = list(FPX.finditer(bytes(a.tx[n0:])))
    ok(m and (int(m[-1].group(1)), int(m[-1].group(2))) == (3, 9), m and m[-1].group(0))
    return [f"material: L PETG (3) / R TPU (9) identical to the panel, settings {a.setting(0)} / {a.setting(1)} C; "
            f"0 and 10 refused; FPX line reports mat=3,9"]

def t_preset_hours():
    """Every preset's hours, from the panel and by command; drying and Always On; nothing else changes."""
    import preset_hours as ph
    half = [int(h * 2) for h in ph.HOURS]
    a, b = Rig(), Rig()
    for c, other in ((0, 1), (1, 0)):
        first = a.d.u8(uc.REC + 4 + 5 * c)                    # the backup's own material: once round, back to it
        for i in [(first + k) % 9 + 1 for k in range(9)]:
            keep = [(r.cnt(other), r.d.u8(uc.REC + 5 + 5 * other), r.setting(other)) for r in (a, b)]
            ok(a.cmd('LR'[c], 'M', i) == ('OK', i), i)
            b.select(c); b.press('set'); b.press('set'); b.press('set'); b.press('down', hold=60, gap=160); b.run(6000)
            for r in (a, b):
                ok(r.d.u8(uc.REC + 4 + 5 * c) == i and r.d.u8(uc.REC + 5 + 5 * c) == half[i - 1] and
                   r.cnt(c) == half[i - 1] * 1800, (c, i, r.cnt(c)))
            ok(keep == [(r.cnt(other), r.d.u8(uc.REC + 5 + 5 * other), r.setting(other)) for r in (a, b)], "other side changed")
            same(a, b, f"preset {i}")
        ok(a.flash_rec()[5 + 5 * c] == half[first - 1], "hours not saved")
    # the time can still be changed afterwards, and a start uses it
    ok(a.cmd('L', 'M', 7) == ('OK', 7) and a.cmd('L', 'H', 9) == ('OK', 9) and a.cnt(0) == 9 * 1800, a.cnt(0))
    # while drying: temperature only, by command and on the panel
    ok(a.cmd('L', 'S', 1) == ('OK', 1), "start"); a.run(5000); t = a.cnt(0)
    ok(a.cmd('L', 'M', 8) == ('OK', 8), "M while drying"); a.run(1000)
    ok(t - 4 <= a.cnt(0) < t and a.d.u8(uc.REC + 5) == 9 and a.setting(0) == 90 and a.d.u8(uc.RUN) == 90, (t, a.cnt(0), a.setting(0)))
    a.set_material(0, 2)
    ok(t - 40 <= a.cnt(0) < t and a.d.u8(uc.REC + 5) == 9 and a.d.u8(uc.RUN) == a.setting(0) == 70, (t, a.cnt(0)))
    # Always On: ends when not drying, stays while drying
    ok(a.cmd('R', 'A', 1) == ('OK', 1) and a.ao(1) == 1, "Always On")
    ok(a.cmd('R', 'M', 4) == ('OK', 4) and a.ao(1) == 0 and a.cnt(1) == 12 * 3600, (a.ao(1), a.cnt(1)))
    a.run(1000); ok(a.cnt(1) == 12 * 3600, "Always On came back")
    ok(a.cmd('R', 'A', 1) == ('OK', 1) and a.cmd('R', 'S', 1) == ('OK', 1), "start Always On"); a.run(3000)
    ok(a.cmd('R', 'M', 3) == ('OK', 3) and a.ao(1) == 1 and a.setting(1) == 65, (a.ao(1), a.setting(1)))
    a.run(1000); ok(a.cnt(1) == 172800, a.cnt(1))
    # Fahrenheit
    f = Rig(); f.d.mu.mem_write(uc.REC, bytes([1])); ok(f.cmd('L', 'M', 8) == ('OK', 8) and f.cnt(0) == 12 * 3600, f.cnt(0))
    ok(f.d.u8(uc.REC + 3) == 194, f.d.u8(uc.REC + 3))
    return ["preset hours: " + ", ".join(f"{h} h" for h in ph.HOURS) + "; same from the panel and by command, saved, one side only; "
            "while drying only the temperature changes; ends Always On unless drying"]

def t_startstop():
    a, b = Rig(), Rig()
    for r in (a, b): r.set_temp(0, 80)
    ok(a.cmd('L', 'S', 1) == ('OK', 1), "start L")
    b.start(0)
    a.run(500); b.run(500)
    same(a, b, "start left at 80 C")
    ok(a.heating(0, 15000), "left not heating after start")
    ok(a.cmd('L', 'S', 1) == ('OK', 1), "start twice")
    ok(a.cmd('L', 'S', 0) == ('OK', 0), "stop L")
    b.run(15000); b.start(0)
    a.run(1000); b.run(1000)
    same(a, b, "stop left")
    ok(a.p.L.duty == 0, "heater on after stop")
    ok(a.cmd('L', 'S', 0) == ('OK', 0), "stop twice")
    ok(a.cmd('L', 'S', 2) == ('RANGE', 0), "S2")
    ok(not a.e_seen, "E code")
    return ["start/stop: identical to a long press (RAM and saved record), heats after start, heater off after stop; repeats harmless"]

def t_busy():
    a = Rig()
    a.select(0); a.press('set')                   # temperature screen open at the panel
    before = a.state()
    ok(a.cmd('L', 'T', 60, wait=200) == ('BUSY', 0) and a.state() == before, "command ran while the menu was open")
    a.run(8000)
    ok(a.cmd('L', 'T', 60) == ('OK', 60), "after the menu closed")
    return ["busy: refused while a menu was open at the panel, accepted once it closed"]

def t_garbage():
    a = Rig()
    a.cmd('L', 'T', 70)
    before = a.state(); n0 = len(a.replies())
    bad = [b'ESP-ROM:esp32c3-api1-20210207\r\nrst:0x1 (POWERON),boot:0xc (SPI_FAST_FLASH_BOOT)\r\n',
           b'!LT85*16\n', b'!LT85*15', b'!lt85*15\n', b'!LT85*1a\n', b'!XT85*0B\n', b'!LT8a5*00\n',
           b'!LT1234*14\n', b'LT85*15\n', b'!LT*1C\n', b'!!!!\n', b'\x00\xff' * 40 + b'\n', b'!LT85*15!LT90*1C' * 3 + b'\n']
    for x in bad:
        a.send(x); a.b.run(200)
    rnd = random.Random(7)
    for _ in range(30):
        a.send(bytes(rnd.choice(b'!LRTHAMS0123456789*ABCDEF\n\r\x00x') for _ in range(rnd.randint(5, 60)))); a.b.run(150)
    a.b.run(500)
    ok(a.state() == before, "garbage changed a setting")
    ok(len(a.replies()) == n0, f"garbage got a reply: {[m.group(0) for m in a.replies()[n0:]]}")
    ok(a.cmd('L', 'T', 75) == ('OK', 75), "a good command after the garbage")
    # two good commands back to back in one burst: both run, one per check
    n1 = len(a.tx); a.send(uc.frame('L', 'T', 72) + uc.frame('R', 'T', 66)); a.b.run(500)
    got = [m.group(0) for m in REPLY.finditer(bytes(a.tx[n1:]))]
    ok(len(got) == 2 and a.setting(0) == 72 and a.setting(1) == 66, got)
    return [f"garbage: {len(bad)} malformed lines (ESP32 boot text, wrong checksums, lowercase, unknown side, "
            f"overlong) and 30 random bursts: no reply, nothing changed; good commands after and back to back work"]

def t_panel_after():
    a = Rig()
    for c, l, n in (('L', 'T', 70), ('L', 'H', 10), ('R', 'M', 2), ('R', 'A', 1)): a.cmd(c, l, n)
    a.set_temp(0, 55); a.set_temp(1, 65); a.start(0)
    ok(a.setting(0) == 55 and a.setting(1) == 65 and a.d.u8(uc.RUN) != 0, "touch keys after commands")
    return ["panel after commands: touch keys still set both chambers and start drying"]

def t_unchanged():
    out = []
    runs = []
    for ctl in (False, True):
        r = Rig(ctl)
        r.set_temp(0, 100); r.set_temp(1, 60); r.start(0); r.start(1)
        trace = []
        for _ in range(240):
            r.run(1000); trace.append((r.p.L.air, r.p.R.air, r.p.L.heater, r.p.R.heater, r.cnt(0), r.cnt(1)))
        runs.append((trace, r.e_seen))
    (t0, e0), (t1, e1) = runs
    dair = max(max(abs(x[0] - y[0]), abs(x[1] - y[1])) for x, y in zip(t0, t1))
    dhtr = max(max(abs(x[2] - y[2]), abs(x[3] - y[3])) for x, y in zip(t0, t1))
    ok(dair < 0.5 and dhtr < 5 and not e0 and not e1, (dair, dhtr, e0, e1))
    return [f"unchanged: 240 s heating both chambers with and without the command patch, no commands: "
            f"air differs by at most {dair:.2f} C, heater {dhtr:.2f} C; no E code"]

def t_version():
    a = Rig()
    want = uc.boot_line(100) + b'\r\n'
    ok(want in bytes(a.tx), bytes(a.tx[:120]))
    ok(b'Software version' not in bytes(a.tx), "factory line still printed")
    return [f"version: boots with {want.strip().decode()!r}"]

SCEN = {n[2:]: f for n, f in list(globals().items()) if n.startswith('t_')}

if __name__ == '__main__':
    want = sys.argv[1:] or list(SCEN)
    for n in want:
        for line in SCEN[n](): print(line)
        sys.stdout.flush()
    print("ALL PASSED")
