# X4L: Dry Harder - MIT license (see LICENSE)
"""python test_model.py       Needs DRYER_BACKUP and keystone. Takes about 15 seconds.

Calls the heater limit's own routines in the emulated firmware and compares them with
heater_limit_model.py, the plain Python version that docs/how-it-was-made.md refers to."""
import os, random, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import build
import compiled, dryer_control as uc
from harness import Board
from heater_limit_model import Limiter, limit_from_line, line_from_cutout
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP

b = Board(build.image('full'), 60, 24, 20, 40); b.run(9000); mu = b.d.mu
names = ('hl_sec', 'hl_cap', 'hl4_eff', 'hl4_sec')
uc.set_learn(True)
try: code = compiled.asm(uc.asm_text(100, True) + "\n.align 2\n" + "".join(f".word {n}\n" for n in names), uc.CODE)
finally: uc.set_learn(False)
at = dict(zip(names, struct.unpack('<4I', code[-16:])))

def call(name, *args):
    for reg, v in zip((UC_ARM_REG_R0, UC_ARM_REG_R1), args): mu.reg_write(reg, v)
    mu.reg_write(UC_ARM_REG_SP, 0x20004F00); mu.reg_write(UC_ARM_REG_LR, 0x08000201)
    mu.emu_start(at[name] | 1, 0x08000200, count=5000)
    return mu.reg_read(UC_ARM_REG_R0)
def put(a, f, v): mu.mem_write(a, struct.pack('<' + f, v))
def get(a, f): return struct.unpack('<' + f, bytes(mu.mem_read(a, struct.calcsize(f))))[0]
def set_air(side, air):
    a = (uc.AIR_L, uc.AIR_R)[side]; put(a + 0x60, 'i', air - 20); put(a + 0x2B, 'B', air < 0)
learned = lambda side: uc.HL4 + 16 + 48 * side
R = random.Random(1); heater_state = get(uc.HEATST, 'I')

for _ in range(400):
    side, line, cap = R.randrange(2), R.randrange(1100, 1350), R.choice((0, 0, R.randrange(95, 136)))
    air = R.choice((-1, R.randrange(20, 1100)))
    put(learned(side) + 44, 'h', line); put(uc.HL + 4 + side, 'B', cap); set_air(side, air)
    put(uc.HL5 + 16 * side, 'B', 0); put(uc.HL5 + 16 * side + 12, 'h', 0)
    call('hl4_eff', side)
    assert get(learned(side) + 36, 'h') == limit_from_line(line, air, cap * 10), (line, air, cap)
print("PASS limit from the line and the air: 400 cases")

for run in range(40):
    side = run & 1; p = uc.HL + 16 + 24 * side; limit = R.randrange(1130, 1330); heater = R.randrange(600, 1200)
    put(p + 17, 'B', 0); put(learned(side) + 36, 'h', limit); m = Limiter()
    for t in range(120):
        heater = min(heater + R.randrange(-12, 16), 1400); request = R.choice((800, 800, 800, 400, 200, R.randrange(801)))
        put(uc.HEAT_T + 2 * side, 'h', heater); put(heater_state + 0x50 + 4 * side, 'I', request)
        call('hl_sec', side); m.second(heater, request, limit)
        real = get(p + 12, 'h'), get(p + 14, 'h'), get(p + 8, 'i'), get(p + 16, 'B')
        assert real == (m.ceiling, m.predicted, m.i, m.near), (run, t, real)
        assert call('hl_cap', request, side) == m.output(heater, request, limit), (run, t)
        assert get(p + 20, 'h') == m.lowest_backstop, (run, t)
print("PASS controller: 4800 seconds")

for k in range(60):
    side = k & 1; q = learned(side); peak, air = R.randrange(1050, 1330), R.randrange(800, 1030)
    mu.mem_write(q, bytes(48)); mu.mem_write(uc.HL5 + 16 * side, bytes(16)); put(uc.HL5 + 16 * side, 'B', 1)
    put(q + 34, 'H', 500); put(uc.HL4 + 8 + 2 * side, 'h', 0); put(uc.HL4 + 12 + side, 'B', 255); put(uc.HL4 + 14 + side, 'B', 0)
    set_air(side, air); put(uc.RUN + side, 'B', 100)
    put(heater_state + 0x50 + 4 * side, 'I', 800); put(uc.TIMER0 + 0x38 + 4 * side, 'I', 800)
    for heater in [peak - 3 * i for i in range(30, -1, -1)] + [peak - 4 * i for i in range(1, 30)]:
        put(uc.HEAT_T + 2 * side, 'h', heater); call('hl4_sec', side)
        if get(q + 46, 'H'): break
    assert get(q + 46, 'H') == 1, "cutout not counted"
    assert (get(q + 40, 'h'), get(q + 42, 'h'), get(q + 44, 'h')) == (peak, air, line_from_cutout(peak, air)), (peak, air)
print("PASS line from a cutout: 60 cases")
