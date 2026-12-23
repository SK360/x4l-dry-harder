# X4L: Dry Harder - MIT license (see LICENSE)
"""python test_update_command.py [case ...]        the main firmware's update command (update_command.c), in the emulator.
Needs DRYER_BACKUP. Checks !LU1 and !LU0, the "passed" entry, and that
everything else behaves exactly as without the update command."""
import os, re, struct, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [HERE, os.path.join(HERE, '..')]
import build  # first: it finds our other folders
import emu_boot as eb, build_updater as bu, update_command as ac, dryer_control as uc
SRC = build.image('learned'); CMD = ac.add_command(SRC)
UP = open(os.path.join(HERE, '..', 'wireless', 'updater.bin'), 'rb').read(); FULL = bu.add_updater(CMD, UP)
U1, U0 = uc.frame('L', 'U', 1), uc.frame('L', 'U', 0)
REC = 0x1D800

def crc(b):
    c = 0xFFFFFFFF
    for x in b:
        c ^= x << 24
        for _ in range(8): c = ((c << 1) ^ 0x04C11DB7 if c >> 31 else c << 1) & 0xFFFFFFFF
    return c
def entry(seq, kind, count=0, fw=0x12345678):
    e = struct.pack('<IBBHI', seq, kind, count, 0, fw); return e + struct.pack('<I', crc(e))
def with_record(img, *entries, at=0):
    b = bytearray(img)
    for i, e in enumerate(entries): b[REC + at + 16 * i:REC + at + 16 * i + 16] = e
    return bytes(b)
def ask(b, line, ms=700):
    n = len(b.d.serial.tx); b.d.serial.send(line); b.run(ms)
    return re.findall(rb'FPR (\S+ \S+ -?\d+)\r\n', bytes(b.d.serial.tx[n:]))
def fine(b):
    b.d.check(); assert not b.d.crashes and not b.d.violations and not b.d.flash_errors
def resets(b): return [c for _, c in b.d.resets]
def message(d, kind, num, p=b''):
    m = bytes([kind, num]) + struct.pack('<H', len(p)) + p
    n = len(d.serial.tx); d.serial.send(b'\xa5\x5a' + m + struct.pack('<I', crc(m))); d.run_ms(200)
    r = bytes(d.serial.tx[n:]); i = r.find(b'\xa5\x5a'); assert i >= 0, r
    k = r[i + 4]; assert struct.unpack('<I', r[i + 6 + k:i + 10 + k])[0] == crc(r[i + 2:i + 6 + k])
    return r[i + 2], r[i + 6:i + 6 + k]

def t_answers():
    b = eb.Board(FULL); b.run(3000)
    assert ask(b, U1) == [b'LU1 BUSY 0'], "not refused just after the start"
    b.run(7000)
    assert ask(b, U0) == [b'LU0 OK 1']
    for bad in (b'!LU1*29\n', b'!LU1\n', b'!LU1*2\n', b'LU1*28\n', b'!RU1*28\n'): assert ask(b, bad) == [], bad
    assert ask(b, uc.frame('R', 'U', 1)) == [b'RU1 CMD 0'] and ask(b, uc.frame('L', 'U', 2)) == [b'LU2 CMD 0']
    assert ask(b, uc.frame('L', 'T', 55)) == [b'LT55 OK 55']
    assert resets(b) == ['power']; fine(b)
    b = eb.Board(CMD); b.run(10000)
    assert ask(b, U0) == [b'LU0 OK 0'] and ask(b, U1) == [b'LU1 FAIL 0'] and resets(b) == ['power']; fine(b)

def t_version():
    want = b'\r\nFPV 1.1\r\n\r\nFPR LV0 OK 0\r\n'
    V0 = uc.frame('L', 'V', 0)
    for img in (FULL, CMD):
        b = eb.Board(img); b.run(3500); d = b.d
        assert bytes(d.serial.tx).count(b'X4L Dry Harder 1.1\r\n') == 1 and b'+' not in d.serial.tx, bytes(d.serial.tx[:400])
        b.run(6000)
        ops, ram = d.flash_ops, None
        for i in range(5):
            n = len(d.serial.tx); assert ask(b, V0) == [b'LV0 OK 0'] and want in d.serial.tx[n:], bytes(d.serial.tx[n:])
        # while drying too, and drying goes on
        ask(b, uc.frame('L', 'S', 1)); b.run(3000); n = len(d.serial.tx)
        assert ask(b, V0) == [b'LV0 OK 0'] and want in d.serial.tx[n:] and d.u8(uc.RUN) == 75
        ask(b, uc.frame('L', 'S', 0)); b.run(500)
        for bad in (b'!LV0*2B\n', b'!LV0\n'): n = len(d.serial.tx); assert ask(b, bad) == [] and b'FPV' not in d.serial.tx[n:], bad
        assert ask(b, uc.frame('L', 'V', 1)) == [b'LV1 CMD 0'] and ask(b, uc.frame('R', 'V', 0)) == [b'RV0 CMD 0']
        assert resets(b) == ['power'] and b'X4L Dry Harder' not in d.serial.tx[n:]; fine(b)
    assert len(ac.tagged(uc.version_bytes(100, True))) == len(uc.VER_ORIG)

def t_refusals():
    b = eb.Board(FULL); b.run(10000); d = b.d
    no = lambda why: ([x for x in ask(b, U1) if x[:3] == b'LU1'] == [b'LU1 BUSY 0'] and resets(b) == ['power']) or sys.exit(f'not refused: {why}')
    for side in 'LR':
        assert ask(b, uc.frame(side, 'S', 1))[0].endswith(b'OK 1'); no(side + ' drying')
        assert ask(b, uc.frame(side, 'S', 0))[0].endswith(b'OK 0')
    b.run(3000)
    for name in ('heatL', 'heatR'):
        setattr(b, name, 51); b.run(6000); no(name + ' 51 C')
        setattr(b, name, 28); b.run(6000)
        b.codes[777] = 4095; setattr(b, name, 777); b.run(6000)
        t = struct.unpack('<2h', bytes(d.mu.mem_read(uc.HEAT_T, 4))); assert -32768 in t, t
        no(name + ' faulty'); setattr(b, name, 28); b.run(6000)
    b.press('set', hold=300); assert d.u8(uc.MENU) != 6; no('menu, by key')
    b.run(15000); assert d.u8(uc.MENU) == 6
    for a, v, why in ((uc.CALST, 3, 'calibrating'),) + \
            (((uc.HL5 + 41, 1, 'choice screen'), (uc.HL5 + 32, 1, 'queued run')) if b'+hl4' in SRC else ()):
        old = d.u8(a); keep = lambda _: d.mu.mem_write(a, bytes([v]))
        d.on_ms.append(keep); b.run(5); no(why); d.on_ms.remove(keep); d.mu.mem_write(a, bytes([old]))
    b.run(1000); ask(b, uc.frame('L', 'S', 0)); b.run(1000)
    assert ask(b, U1, 300) == [b'LU1 OK 1'] and resets(b) == ['power', 'software'], (resets(b), bytes(d.serial.tx[-200:]))
    fine(b)

def t_handover():
    b = eb.Board(FULL); b.run(10000); d = b.d
    before = d.flash_image(); on = len(d.heaters.events('on'))
    assert ask(b, U1, 300) == [b'LU1 OK 1'] and resets(b) == ['power', 'software']
    k, p = message(d, 1, 7); assert k == 0x81 and p[2] == 1, (k, p)
    n = len(d.serial.tx); k, p = message(d, 6, 8); assert k == 0x82
    b.run(7000); assert b'X4L Dry Harder' in d.serial.tx[n:]
    assert ask(b, U0) == [b'LU0 OK 1'] and d.flash_image() == before and len(d.heaters.events('on')) == on; fine(b)

def recs(d):
    f = d.flash_image()[REC:0x1E800]; return [f[i:i + 16] for i in range(0, 4096, 16) if f[i:i + 16] != b'\xff' * 16]
def t_passed():
    # without the updater in the image, so the entries stay as given here
    s1 = entry(5, 3, 1)
    b = eb.Board(with_record(CMD, s1)); b.run(70000); assert recs(b.d) == [s1], "passed without a command"
    ask(b, U0); assert recs(b.d) == [s1, entry(6, 4)], recs(b.d)
    n = b.d.flash_ops; ask(b, U0); b.run(2000); assert b.d.flash_ops == n; fine(b)
    b = eb.Board(with_record(CMD, s1)); b.run(3000); assert ask(b, uc.frame('R', 'T', 60)); b.run(52000)
    assert recs(b.d) == [s1], "passed too early"
    b.run(15000); assert recs(b.d) == [s1, entry(6, 4)]; fine(b)
    # the count starts again after a restart
    b = eb.Board(with_record(CMD, s1)); b.run(3000); ask(b, U0); b.run(50000)
    b.d.regs[0x40000000] = 0; b.d._restart('software'); b.run(20000); assert recs(b.d) == [s1], "count kept over a restart"
    fine(b)
    # a damaged entry after it is skipped; the second page works; other states get nothing
    bad = b'\x00' * 8 + b'\xff' * 8
    for old, at, want in (((s1, bad), 0, entry(6, 4)), ((s1,), 0x800, entry(6, 4)), ((), 0, None), ((entry(5, 2),), 0, None),
                          ((entry(5, 1),), 0, None), ((entry(5, 4),), 0, None), ((s1, entry(6, 4)), 0, None), ((bad,), 0, None)):
        b = eb.Board(with_record(CMD, *old, at=at)); b.run(3000); ask(b, U0); n = b.d.flash_ops; b.run(67000)
        assert recs(b.d) == list(old) + ([want] if want else []), (old, recs(b.d))
        assert want or b.d.flash_ops == n; fine(b)

def t_same():
    """The same script on the image with and without the update command: screen, heaters, serial, flash."""
    def script(img):
        b = eb.Board(img); d = b.d; tr = []
        d.on_ms.append(lambda d: tr.append((bytes(d.lcd.ram), d.regs.get(0x40012C38, 0), d.regs.get(0x40012C3C, 0))))
        b.run(4000)
        # 60 C, whatever the preset is: at 65 the ring's animation can end up a step apart, with the heaters the same
        for side, c, v in (('L', 'M', 3), ('R', 'H', 9), ('L', 'T', 60), ('L', 'S', 1), ('R', 'C', 120), ('L', 'X', 1)):
            ask(b, uc.frame(side, c, v))
        for t in (40, 60, 80, 95): b.heatL = t; b.run(2500)
        b.press('up'); b.press('set'); b.press('up', 'down', hold=3500); b.run(1500); b.press('set'); b.run(2000)
        ask(b, uc.frame('L', 'S', 0)); b.run(3000); fine(b)
        return tr, bytes(d.serial.tx), d.flash_image()
    (a, x, f), (b, y, g) = script(SRC), script(CMD)
    assert max(i[1] for i in a) > 0
    assert x == y, "serial differs"
    assert f[0x1E800:] == g[0x1E800:] and g[0xC000:0x1E800] == b'\xff' * 0x12800
    # The same changes in the same order. A pass of the main loop takes 10 ms or more, so one can land a pass apart.
    def changes(t): return [(0, t[0])] + [(i, t[i]) for i in range(1, len(t)) if t[i] != t[i - 1]]
    for what, part in (('screen', lambda i: i[0]), ('heaters', lambda i: i[1:])):
        p, q = changes([part(i) for i in a]), changes([part(i) for i in b])
        assert [v for _, v in p] == [v for _, v in q], what + ' changes differ'
        late = max(abs(i - j) for (i, _), (j, _) in zip(p, q)); assert late <= 15, (what, late)
        print(f'  {what}: {len(p)} changes, the same, at most {late} ms apart')

def t_update():
    """The whole chain: asked over serial, sent, installed, tried, passed, and a normal start after that."""
    new = bytearray(CMD); i = new.index(b'Harder 1.1') + 7; new[i:i + 3] = b'1.2'; new = bytes(new)
    b = eb.Board(FULL); b.run(10000); d = b.d
    assert ask(b, U1, 300) == [b'LU1 OK 1']; assert message(d, 1, 1)[1][2] == 1
    end = 0xC000
    while new[end - 4:end] == b'\xff' * 4: end -= 4
    fw = new[0x800:end]
    h = b'FPUP' + struct.pack('<HH', 1, 64) + d.chip_id + struct.pack('<III', len(fw), crc(fw), crc(SRC[:2048])) + \
        b'test'.ljust(24, b'\0') + bytes(4); h += struct.pack('<I', crc(h))
    assert message(d, 2, 2, h)[0] == 0x82
    for o in range(0, len(fw), 256): assert message(d, 3, o >> 8 & 255, struct.pack('<I', o) + fw[o:o + 256])[0] == 0x82
    assert message(d, 4, 3)[0] == 0x82 and message(d, 5, 4, h[24:28])[0] == 0x82
    n = len(d.serial.tx); assert d.run_until(lambda: b'Harder 1.2' in d.serial.tx[n:], 9000)
    f = d.flash_image(); assert f[0x800:0xC000] == new[0x800:0xC000]
    assert f[:0x800] == FULL[:0x800] and f[0x18000:0x1A000] == FULL[0x18000:0x1A000] and f[0x1E800:0x1F800] == FULL[0x1E800:0x1F800]
    b.run(3000); assert ask(b, U0) == [b'LU0 OK 2'] and recs(d)[-1][4] == 3
    b.run(68000); assert recs(d)[-1][4] == 4 and recs(d)[-1][8:12] == h[24:28], recs(d)
    assert ask(b, U0) == [b'LU0 OK 1'], 'still on trial'
    ops = d.flash_ops
    for _ in range(4): d.power_up(); b.run(3500); assert b'Harder 1.2' in d.serial.tx[-2500:]
    assert d.flash_ops == ops and not d.heaters.events('on'); fine(b)

if __name__ == '__main__':
    for n in sys.argv[1:] or ('answers', 'version', 'refusals', 'handover', 'passed', 'same', 'update'):
        t = time.time(); globals()['t_' + n](); print(f'PASS {n} ({time.time() - t:.0f} s)', flush=True)
