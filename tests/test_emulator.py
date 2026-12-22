# X4L: Dry Harder - tests of emu_boot.py (the emulator for updater tests)
"""python test_emulator.py [names]        Needs DRYER_BACKUP (your factory backup)
(default: the folder DRYER_BACKUP is in).  Small Thumb programs stand in for an updater."""
import os, re, struct, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, '..')]
import build
from keystone import Ks, KS_ARCH_ARM, KS_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_R0
import emu_boot as eb
import harness

KS = Ks(KS_ARCH_ARM, KS_MODE_THUMB)
UPD, RES = 0x08018000, 0x20000400         # updater base; where programs leave their results

# ---------------- building stand-in programs ----------------
def asm(src, at):
    def li(m):
        v = eval(m.group(2), {}, {'RES': RES})
        return f'movw {m.group(1)}, #{v & 0xFFFF}\n movt {m.group(1)}, #{v >> 16}'
    src = re.sub(r'\bli (r\d+|ip), *([^\n]+)', li, src)
    return bytes(KS.asm(src, at)[0])

def program(main, base=0x08000000, tick='bx lr', sp=0x20001000):
    """Vector table + code. The SysTick vector points at `tick`; every other handler hangs."""
    h, m = base + 0x80, base + 0x200
    hang = base + 0x7C
    img = bytearray(b'\xff' * 0x200)
    vec = [sp, m | 1] + [hang | 1] * 13 + [h | 1]
    img[:64] = struct.pack('<16I', *vec)
    img[0x7C:0x7E] = asm('b .', hang)
    t = asm(tick, h); assert len(t) <= 0x180
    img[0x80:0x80 + len(t)] = t
    return bytes(img) + asm(main, m)

def boot(main, base=0x08000000, tick='bx lr', **kw):
    """A dryer whose flash holds only this program (page 0 also sends reset to it)."""
    p = program(main, base, tick)
    flash = bytearray(b'\xff' * eb.FSIZE)
    flash[base - eb.FLASH:base - eb.FLASH + len(p)] = p
    if base != eb.FLASH: flash[:64] = p[:64]
    return eb.Dryer(bytes(flash), **kw)

CLOCKS = '''
 li r0, 0x40021018
 ldr r1, [r0]
 li r2, 0x400D
 orrs r1, r2
 str r1, [r0]
'''
HEATERS_OFF = CLOCKS + '''
 li r0, 0x40010814
 li r1, 0x600
 str r1, [r0]
 li r0, 0x40010804
 ldr r1, [r0]
 bic r1, r1, #0xFF0
 orr r1, r1, #0x220
 str r1, [r0]
'''
def uart(baud_div=69):                     # reset clock is 8 MHz: 8e6/69 = 115942
    return HEATERS_OFF + f'''
 li r0, 0x40010004
 movs r1, #4
 str r1, [r0]
 li r0, 0x40010C00
 ldr r1, [r0]
 bic r1, r1, #0xFF000000
 orr r1, r1, #0x4B000000
 str r1, [r0]
 li r7, 0x40013800
 li r1, {baud_div}
 str r1, [r7, #8]
 li r1, 0x200C
 str r1, [r7, #0xC]
'''
UNLOCK = '''
 li r0, 0x40022004
 li r1, 0x45670123
 str r1, [r0]
 li r1, 0xCDEF89AB
 str r1, [r0]
 li r6, 0x40022000
'''
def erase(addr):                           # r6 = FMC
    return f'''
 movs r1, #2
 str r1, [r6, #0x10]
 li r1, {addr}
 str r1, [r6, #0x14]
 movs r1, #0x42
 str r1, [r6, #0x10]
'''
def prog(addr, value, size=4):
    return f'''
 movs r1, #1
 str r1, [r6, #0x10]
 li r2, {addr}
 li r3, {value}
 {'str' if size == 4 else 'strh' if size == 2 else 'strb'} r3, [r2]
'''
def save(off, reg='r3'):
    return f'\n li ip, RES+{off}\n str {reg}, [ip]\n'
END = '\ndone:\n b done\n'

def raises(fn, text):
    try: fn()
    except eb.Crash as e:
        assert text in str(e), str(e); return str(e)
    raise AssertionError('no crash reported')

# ---------------- 1. restart ----------------
RESTARTS = HEATERS_OFF + f'''
 li r0, 0x20000100
 ldr r3, [r0]
''' + save(0) + '''
 li r0, 0x40021024
 ldr r3, [r0]
''' + save(4) + '''
 li r1, 0x01000000
 str r1, [r0]
 li r0, 0x40010800
 ldr r3, [r0]
''' + save(8) + '''
 li r0, 0xE000ED08
 ldr r3, [r0]
''' + save(12) + '''
 li r3, 0x20000000
 str r3, [r0]
 li r0, 0x20000100
 ldr r3, [r0]
 li r4, 0x12340000
 eor r2, r3, r4
 cmp r2, #3
 blo counted
 movs r2, #0
counted:
 adds r3, r4, r2
 adds r3, #1
 str r3, [r0]
 cmp r2, #0
 bne stage2
 li r0, 0xE000ED0C
 li r1, 0x05FA0004
 str r1, [r0]
stuck:
 b stuck
stage2:
 cmp r2, #1
 bne done
 li r0, 0x40003000
 li r1, 0x5555
 str r1, [r0]
 movs r1, #3
 str r1, [r0, #4]
 li r1, 1249
 str r1, [r0, #8]
 li r1, 0xCCCC
 str r1, [r0]
''' + END

def t_restart():
    d = boot(RESTARTS)
    seen = []; real = d._restart
    grab = lambda: seen.append((len(d.resets), d.u32(RES), d.u32(RES + 4), d.u32(RES + 8), d.u32(RES + 12)))
    d._restart = lambda cause: (grab(), real(cause))      # what each run of the program had saved
    d.run_ms(3000); grab(); d._restart = real
    why = [c for _, c in d.resets]
    assert why == ['power', 'software', 'watchdog'], d.resets
    per = {s[0]: s[1:] for s in seen}
    assert per[1][0] == 0xA5A5A5A5, 'RAM at power-up is not the pattern'
    assert per[2][0] == 0x12340001, 'software reset lost RAM'
    assert per[3][0] == 0x12340002, 'watchdog reset lost RAM'
    assert per[1][1] == eb.PORF | eb.EPRF and per[2][1] == eb.SWF | eb.EPRF and per[3][1] == eb.FWDGTF | eb.EPRF, \
        [hex(per[i][1]) for i in (1, 2, 3)]
    assert all(per[i][2] == 0x44444444 and per[i][3] == 0 for i in per), 'GPIO or VTOR not reset'
    # (reload+1) * 32 / 40 kHz = 1000 ms
    dt = d.resets[2][0] - d.resets[1][0]
    assert 998 <= dt <= 1003, dt
    d.run_ms(1500); assert len(d.resets) == 3, 'watchdog survived its own reset'
    d.power_off(); seen.clear(); d._restart = lambda cause: (grab(), real(cause))
    d.power_up(); d.run_ms(20); d._restart = real
    assert seen[1][1] == 0xA5A5A5A5 and seen[1][2] == eb.PORF | eb.EPRF, seen[1]     # seen[0]: before power-up
    print(f'PASS restart: power-up/software/watchdog; RAM, reset flags, GPIO and VTOR; watchdog after {dt} ms')
    # the reset address is re-read from flash
    d = boot('movs r3, #1' + save(0) + END)
    d.run_ms(2); assert d.u32(RES) == 1
    d.flash_load(0x08000800, asm('movs r3, #2' + save(0) + END, 0x08000800))
    d.flash_load(0x08000000, struct.pack('<II', 0x20000800, 0x08000801))
    d.run_ms(2); assert d.u32(RES) == 1
    d.power_up(); d.run_ms(2); assert d.u32(RES) == 2
    print('PASS restart: stack and reset address come from the flash as it is now')

# ---------------- 2. code anywhere ----------------
def t_anywhere():
    # polled updater at UPD: no interrupts. COUNTFLAG with 1 ms and 100 us periods.
    def polled(load, n):
        return HEATERS_OFF + f'''
 li r0, 0xE000E010
 li r1, {load}
 str r1, [r0, #4]
 movs r1, #0
 str r1, [r0, #8]
 movs r1, #5
 str r1, [r0]
 li r4, {n}
wait:
 ldr r1, [r0]
 tst r1, #0x10000
 beq wait
 subs r4, #1
 bne wait
 movs r3, #1
''' + save(0) + END
    for load, n, ms in ((7999, 50, 50), (799, 500, 50)):     # 8 MHz clock at reset
        d = boot(polled(load, n), UPD, tick='udf #0')
        took = 0
        while not d.u32(RES) == 1 and took < 500: d.run_ms(1); took += 1
        assert ms <= took <= ms + 2 and not d.crashes, (load, took, d.crashes)
    print('PASS anywhere: updater at 0x08018000 runs with no injected ticks (its SysTick vector would crash); '
          'polled COUNTFLAG times 50 ms right with 1 ms and 100 us periods')
    # interrupt SysTick with a moved vector table, in RAM
    moved = HEATERS_OFF + '''
 li r0, 0x20000200
 li r1, new_handler + 0
''' if False else None
    body = HEATERS_OFF + '''
 li r0, 0x2000023C
 li r1, 0x08018081
 str r1, [r0]
 li r0, 0xE000ED08
 li r1, 0x20000200
 str r1, [r0]
 li r0, 0xE000E010
 li r1, 7999
 str r1, [r0, #4]
 movs r1, #7
 str r1, [r0]
''' + END
    tick = 'movw r0, #0x404\n movt r0, #0x2000\n ldr r1, [r0]\n adds r1, #1\n str r1, [r0]\n bx lr'
    p = program(body, UPD, tick)
    flash = bytearray(b'\xff' * eb.FSIZE); flash[0x18000:0x18000 + len(p)] = p
    flash[:64] = p[:64]; flash[0x3C:0x40] = struct.pack('<I', 0x0800007D)   # table 0: a handler that hangs
    d = eb.Dryer(bytes(flash)); d.run_ms(1); d.mu.mem_write(RES + 4, bytes(4)); d.run_ms(100)
    assert d.u32(RES + 4) == 100, d.u32(RES + 4)
    d.power_up(); assert d.regs.get(eb.VTOR, 0) == 0
    print('PASS anywhere: SysTick follows VTOR into a RAM vector table, one tick per ms')

def t_crash():
    d = boot('li r0, 0x08010001\n bx r0'); e = raises(lambda: d.run_ms(5), 'blank flash')
    assert d.crashes[0][2] == 0x08010000, d.crashes
    for name, src, text in (('unmapped', 'li r0, 0x00800001\n bx r0', 'UNMAPPED'),
                            ('invalid instruction', 'udf #0', 'INSN_INVALID'),
                            ('beyond RAM', 'li r0, 0x20008000\n ldr r1, [r0]', 'UNMAPPED'),
                            ('SysTick return address', 'li r0, 0x30000001\n bx r0', 'unmapped'),
                            ('factory trap', 'li r0, 0x0800025B\n bx r0', None)):
        d = boot(src)
        if text is None:
            d.flash_load(0x0800025A, b'\xfe\xe7'); text = 'fault handler'
        raises(lambda: d.run_ms(5), text)
    print('PASS crash: blank flash, unmapped, invalid instruction, beyond 32 KB RAM, fault handler all reported')
    hang = CLOCKS + '''
 li r0, 0x40003000
 li r1, 0x5555
 str r1, [r0]
 movs r1, #3
 str r1, [r0, #4]
 li r1, 624
 str r1, [r0, #8]
 li r1, 0xCCCC
 str r1, [r0]
 li r0, 0x08010001
 bx r0
'''
    d = boot(hang, on_crash='hang'); d.run_ms(400); assert d.hung and len(d.resets) == 1
    d.run_ms(200)
    assert [c for _, c in d.resets[:2]] == ['power', 'watchdog'] and 495 <= d.resets[1][0] <= 505, d.resets
    print('PASS crash: on_crash="hang" leaves the chip stuck until the watchdog (500 ms) restarts it')

# ---------------- 3. flash that changes under running code ----------------
FUNC = 0x08010000
def t_selfmod():
    ret = lambda n: struct.unpack('<I', asm(f'movs r0, #{n}\n bx lr', 0))[0]
    body = HEATERS_OFF + UNLOCK + f'''
 li r5, {FUNC + 1}
 blx r5
''' + save(0, 'r0') + erase(FUNC) + prog(FUNC, ret(2)) + '\n blx r5\n' + save(4, 'r0') + erase(FUNC) + \
        prog(FUNC, ret(3) & 0xFFFF, 2) + prog(FUNC + 2, ret(3) >> 16, 2) + '\n blx r5\n' + save(8, 'r0') + \
        erase(FUNC) + '\n blx r5\n' + save(12, 'r0') + END
    for kw in (dict(erase_us=0, program_us=0), dict()):
        d = boot(body, **kw)
        d.flash_load(FUNC, struct.pack('<I', ret(1)))
        e = raises(lambda: d.run_ms(500), 'blank flash')
        assert [d.u32(RES + 4 * i) for i in range(3)] == [1, 2, 3], [d.u32(RES + 4 * i) for i in range(3)]
        assert d.crashes[0][2] == FUNC and not d.flash_errors, (d.crashes, d.flash_errors)
        assert d.u32(FUNC) == d.u32(FUNC - eb.FLASH) == 0xFFFFFFFF and d.flash_ops == 6, d.flash_ops
    print('PASS selfmod: erased and rewritten code (32- and 16-bit) runs the new bytes; erased code crashes; alias in step')
    # rejected writes leave flash alone and are reported
    d = boot(HEATERS_OFF + prog(FUNC, 0) + '\n' if False else HEATERS_OFF + 'li r2, 0x08010000\n movs r3, #0\n str r3, [r2]' + END)
    d.run_ms(2); assert d.u32(FUNC) == 0xFFFFFFFF and d.flash_errors and d.flash_ops == 0
    body = HEATERS_OFF + UNLOCK + prog(FUNC, 0x11112222) + prog(FUNC, 0) + '\n ldr r3, [r6, #0xC]\n' + save(0) + \
        prog(FUNC + 8, 0x33, 1) + END
    d = boot(body); d.run_ms(5)
    assert d.u32(FUNC) == 0x11112222 and d.u32(FUNC + 8) == 0xFFFFFFFF and len(d.flash_errors) == 2, d.flash_errors
    assert d.u32(RES) & eb.PGERR, hex(d.u32(RES))
    try: d.check()
    except AssertionError: pass
    else: raise AssertionError('check() passed')
    print('PASS selfmod: locked, non-blank and byte writes are refused, set PGERR and fail check()')

# ---------------- 4. power cuts ----------------
SRC, DST = 0x0800C000, 0x0800E000
WORDS = [0x1000 * i + 0x0F0F1234 for i in range(10)]
def copy_job():
    """Erase two pages, copy 5 words into each and one more as two halfwords. Safe to repeat."""
    body = HEATERS_OFF + UNLOCK + erase(DST) + erase(DST + 0x800)
    for i, _ in enumerate(WORDS):
        dst = DST + (i // 5) * 0x800 + 4 * (i % 5)
        body += f'\n li r4, {SRC + 4 * i}\n ldr r3, [r4]\n li r2, {dst}\n movs r1, #1\n str r1, [r6, #0x10]\n str r3, [r2]\n'
    body += prog(DST + 0x20, 0xBEEF, 2) + prog(DST + 0x22, 0xCAFE, 2) + END
    return body

def job_dryer(**kw):
    d = boot(copy_job(), **kw)
    d.flash_load(SRC, struct.pack('<10I', *WORDS))
    for p in (DST, DST + 0x800): d.flash_load(p, b'\x5a' * 0x800)
    return d

def expected(n):
    """The two destination pages after n complete operations."""
    pages = bytearray(b'\x5a' * 0x1000)
    ops = [(0, b'\xff' * 0x800), (0x800, b'\xff' * 0x800)]
    ops += [((i // 5) * 0x800 + 4 * (i % 5), struct.pack('<I', w)) for i, w in enumerate(WORDS)]
    ops += [(0x20, b'\xef\xbe'), (0x22, b'\xfe\xca')]
    for off, data in ops[:n]: pages[off:off + len(data)] = data
    return bytes(pages), ops

def t_powercut():
    d = job_dryer(); d.run_ms(400)
    total = d.flash_ops
    assert total == 14 and d.flash_image()[DST - eb.FLASH:DST - eb.FLASH + 0x1000] == expected(14)[0], total
    d.check()
    rest = d.flash_image()
    out = lambda d: d.flash_image()[DST - eb.FLASH:DST - eb.FLASH + 0x1000]
    cuts = 0; partials = {}
    for n in range(total):
        for during, seed in ((False, 0), (True, 0), (True, 1), (True, 2), (True, 3)):
            d = job_dryer(); d.cut_power(n, during=during, seed=seed)
            assert d.run_ms(400) is False and not d.powered and d.flash_ops == n, (n, during, d.flash_ops)
            got = out(d); before, ops = expected(n)
            off, data = ops[n]
            k = len(data)
            assert got[:off] == before[:off] and got[off + k:] == before[off + k:], (n, during, 'other bytes changed')
            if not during:
                assert got == before, (n, 'between')
            else:
                old, new, now = before[off:off + k], data, got[off:off + k]
                o, w, g = (int.from_bytes(x, 'little') for x in (old, new, now))
                if data[:4] == b'\xff' * 4 and k == 0x800: assert g | o == g, 'erase cleared a bit'
                else: assert g & w == w and g | o == o, 'program made an impossible value'
                partials[(n, seed)] = now
            cuts += 1
            img = d.flash_image()
            assert img[:DST - eb.FLASH] == rest[:DST - eb.FLASH]
            d.run_ms(5); assert d.flash_image() == img, 'something happened with the power off'
            d.power_up(); d.run_ms(400); d.check()
            assert out(d) == expected(14)[0], (n, during, seed, 'did not finish after power-up')
    mid = [v for (n, s), v in partials.items() if n < 2 and v not in (b'\xff' * 0x800, b'\x5a' * 0x800)]
    assert len(mid) == 8, len(mid)
    words = [v for (n, s), v in partials.items() if n >= 2 and v != b'\xff' * len(v) and v != expected(14)[1][n][1]]
    assert len(words) >= 40, len(words)
    d = job_dryer(); d.cut_power(1, during=True, seed=2); d.run_ms(400)
    assert out(d)[0x800:] == partials[(1, 2)] != partials[(1, 3)], 'seed does not reproduce'
    d = job_dryer(); d.cut_power(total); assert d.run_ms(400) and d.powered and d.flash_ops == total
    print(f'PASS powercut: all {total} operations swept, {cuts} cuts (between, and 4 seeds part-way); '
          f'flash exact or a possible partial value, job completes after power-up; reproducible')

# ---------------- 5. protected pages ----------------
def t_protect():
    def run(base, addr, **kw):
        d = boot(HEATERS_OFF + UNLOCK + erase(addr) + prog(addr + 0x400 if base != addr else addr + 0x7F0, 1) + END,
                 base, erase_us=0, program_us=0, **kw)
        d.run_ms(3); return d
    for addr, name in ((0x08000000, 'page 0'), (0x08019800, 'updater'), (0x0801E800, 'learned lines'),
                       (0x0801F800, 'settings')):
        body = HEATERS_OFF + UNLOCK + prog(addr + 0x7F0, 1) + erase(addr) + END
        d = boot(body, UPD, erase_us=0, program_us=0); d.run_ms(3)
        kinds = [v[0] for v in d.violations]
        assert kinds == ['program', 'erase'], (name, d.violations)
        try: d.check()
        except AssertionError as e: assert 'violations' in str(e) or 'flash' in str(e) or 'crash' in str(e)
        else: raise AssertionError('check() passed')
    print('PASS protect: updater writing page 0, itself, or a data page is recorded (program and erase)')
    d = boot(HEATERS_OFF + UNLOCK + erase(0x0801F800) + prog(0x0801F800, 1) + END); d.run_ms(100); d.check()
    d = boot(HEATERS_OFF + UNLOCK + erase(0x08000000) + END, 0x08000800); d.run_ms(100)
    assert d.violations[0][0] == 'erase' and d.violations[0][1] == 0x08000000
    d = boot(HEATERS_OFF + UNLOCK + erase(0x08010000) + END); d.protect.append((0x08010400, 0x08010400)); d.run_ms(100)
    assert len(d.violations) == 1
    d = boot(HEATERS_OFF + 'li r2, 0x1FFFF800\n movs r3, #0\n str r3, [r2]' + END); d.run_ms(3)
    assert d.violations[0][0] == 'option-bytes'
    print('PASS protect: main code may write data pages but not page 0; ranges configurable; option bytes caught')

# ---------------- 6. serial ----------------
def echo(delay=0, baud_div=69):
    return uart(baud_div) + f'''
 li r5, RES+0x100
 movs r4, #0
next:
 ldr r1, [r7]
 tst r1, #8
 beq noore
 ldr r3, RES_PLACEHOLDER
noore:
''' if False else uart(baud_div) + f'''
 movs r4, #0
next:
 ldr r1, [r7]
 tst r1, #8
 beq noore
 adds r4, #1
 li ip, RES
 str r4, [ip]
noore:
 tst r1, #0x20
 beq next
 ldr r2, [r7, #4]
 str r2, [r7, #4]
 li r3, {delay}
 cmp r3, #0
 beq next
spin:
 subs r3, #1
 bne spin
 b next
'''

def t_serial():
    msg = bytes(range(256)) * 2
    d = boot(echo(), UPD); d.run_ms(5); d.serial.send(msg); d.run_ms(60)
    assert bytes(d.serial.tx) == msg and not d.serial.lost and d.u32(RES) == 0xA5A5A5A5, (len(d.serial.tx), d.serial.lost[:3])
    t = d.serial.tx_log; us = (t[-1][0] - t[0][0]) / (len(t) - 1)
    assert 85 < us < 89, us
    d.power_up(); d.run_ms(5); n = len(d.serial.tx); d.serial.send(b'again'); d.run_ms(3)
    assert bytes(d.serial.tx[n:]) == b'again'
    print(f'PASS serial: 512 bytes echoed by a polled receiver at 115200 ({us:.1f} us a byte), and after a restart')
    d = boot(echo(delay=2000), UPD); d.run_ms(5); d.serial.send(b'0123456789' * 3); d.run_ms(30)
    lost = [x for x in d.serial.lost if x[2] == 'overrun']
    assert lost and d.u32(RES) != 0xA5A5A5A5 and len(d.serial.tx) + len(lost) == 30, (len(lost), len(d.serial.tx))
    print(f'PASS serial: a slow reader gets ORERR; {len(lost)} of 30 bytes reported lost to overrun')
    d = boot(echo(baud_div=1042), UPD); d.run_ms(5); d.serial.send(b'x'); d.run_ms(3)
    assert d.serial.lost[0][2] == 'baud', d.serial.lost
    d = boot(echo().replace('movs r1, #4\n str r1, [r0]', 'movs r1, #0\n str r1, [r0]'), UPD)
    d.run_ms(5); d.serial.send(b'x'); d.run_ms(3)
    assert d.serial.lost[0][2] == 'rx-off' and not d.serial.tx
    d = boot(echo().replace('li r2, 0x400D', 'li r2, 0x4005'), UPD); d.run_ms(5)
    assert d.clock_errors, 'GPIOB clock off not noticed'
    print('PASS serial: wrong baud, missing AFIO remap and a gated-off clock are caught')
    # DMA0 channel 4, circular, 16 bytes
    body = uart() + '''
 li r0, 0x40021014
 movs r1, #0x15
 str r1, [r0]
 li r0, 0x40020000
 li r1, 0x20000600
 str r1, [r0, #0x64]
 movs r1, #16
 str r1, [r0, #0x5C]
 li r1, 0x40013804
 str r1, [r0, #0x60]
 movs r1, #0xA1
 str r1, [r0, #0x58]
 movs r1, #0x40
 str r1, [r7, #0x14]
''' + END
    d = boot(body); d.run_ms(3); d.serial.send(bytes(range(40))); d.run_ms(10)
    ring = bytes(d.mu.mem_read(0x20000600, 16))
    assert ring == bytes(range(32, 40)) + bytes(range(24, 32)) and d.regs[eb.DMA4_CNT] == 8, ring.hex()
    print('PASS serial: DMA0 channel 4 circular receive wraps as the main firmware expects')

def t_stall():
    """Bytes arriving while flash is busy."""
    body = uart() + UNLOCK + erase(0x08010000) + '\n movs r4, #0\nnext:\n ldr r1, [r7]\n tst r1, #0x20\n beq next\n' \
        ' ldr r2, [r7, #4]\n adds r4, #1\n' + save(0, 'r4') + '\n b next\n'
    for us, lose in ((45000, True), (0, False)):
        d = boot(body, UPD, erase_us=us)
        d.serial.send(bytes(50), delay_ms=1); d.run_ms(100)
        lost = sum(x[2] == 'overrun' for x in d.serial.lost)
        assert d.u32(RES) + lost == 50 and (lost >= 40) == lose and (lose or not lost), (us, lost, d.u32(RES))
    print('PASS stall: an erase run from flash stalls the CPU and a polled receiver overruns')
    # the same erase started from RAM: the CPU carries on and sees BUSY
    ramcode = asm('''
 movs r1, #0x42
 str r1, [r6, #0x10]
 movs r4, #0
busy:
 ldr r1, [r7]
 tst r1, #0x20
 beq nobyte
 ldr r2, [r7, #4]
 adds r4, #1
nobyte:
 ldr r1, [r6, #0xC]
 tst r1, #1
 bne busy
 bx lr
''', 0x20000800)
    copy = ''.join(f'\n li r0, {0x20000800 + i}\n li r1, {struct.unpack("<I", ramcode[i:i + 4].ljust(4, bytes(1)))[0]}\n str r1, [r0]\n'
                   for i in range(0, len(ramcode), 4))
    body = uart() + UNLOCK + copy + '''
 movs r1, #2
 str r1, [r6, #0x10]
 li r1, 0x08010000
 str r1, [r6, #0x14]
 li r0, 0x20000801
 blx r0
''' + save(0, 'r4') + END
    d = boot(body, UPD); d.serial.send(bytes(50), delay_ms=1); d.run_ms(100)
    assert d.u32(RES) == 50 and not d.serial.lost and not d.crashes and d.flash_ops == 1, (d.u32(RES), d.serial.lost[:3])
    print('PASS stall: the same erase from RAM reports BUSY for its duration and loses no bytes')
    d = boot(HEATERS_OFF + UNLOCK + erase(0x08010000) + 'movs r3, #1' + save(0) + END, UPD)
    d.run_ms(1); took = 1
    while d.u32(RES) != 1: d.run_ms(1); took += 1
    assert 45 <= took <= 47, took
    # an erase inside a conditional (IT) block and then a plain one: both happen, both take time.
    # Code after a conditional one runs before the time passes (see emu_boot.py), so its 'A' is early.
    body = uart() + UNLOCK + '''
 movs r1, #2
 str r1, [r6, #0x10]
 li r1, 0x08010000
 str r1, [r6, #0x14]
 movs r1, #0x42
 movs r2, #65
 cmp r1, #0x42
 itt eq
 streq r1, [r6, #0x10]
 streq r2, [r7, #4]
 str r1, [r6, #0x10]
 str r2, [r7, #4]
''' + END
    e = boot(body, UPD); e.run_ms(120)
    ts = [t for t, _ in e.serial.tx_log]
    assert e.flash_ops == 2 and len(ts) == 2 and e.stall == 0 and e.ms == 120, (e.flash_ops, ts)
    body = uart() + UNLOCK + erase(0x08010000) + '\n movs r2, #65\n str r2, [r7, #4]\n' + END
    e = boot(body, UPD); e.run_ms(60)
    assert e.flash_ops == 1 and 45000 <= e.serial.tx_log[0][0] < 46000, e.serial.tx_log
    print(f'PASS stall: a page erase takes {took} ms of emulated time (default 45 ms; program 40 us)')

# ---------------- 7. chip ID ----------------
def t_chipid():
    body = uart() + '''
 li r5, 0x1FFFF7E8
 movs r4, #12
next:
 ldrb r1, [r5]
 adds r5, #1
wait:
 ldr r2, [r7]
 tst r2, #0x80
 beq wait
 str r1, [r7, #4]
 subs r4, #1
 bne next
''' + END
    want = bytes.fromhex('00112233445566778899aabb')
    d = boot(body, UPD, chip_id=want); d.run_ms(5); assert bytes(d.serial.tx) == want and d.chip_id == want
    other = bytes(range(100, 112)); d.chip_id = other; d.power_up(); d.run_ms(5)
    assert bytes(d.serial.tx[12:]) == other and d.u16(0x1FFFF7E0) == 128
    print('PASS chipid: the 12 bytes at 0x1FFFF7E8 are settable and survive a restart')

# ---------------- 8. heaters ----------------
TIMER = '''
 li r0, 0x40021018
 ldr r1, [r0]
 orr r1, r1, #0x800
 str r1, [r0]
 li r5, 0x40012C00
 li r1, 799
 str r1, [r5, #0x2C]
 li r1, 0x6000
 str r1, [r5, #0x18]
 li r1, 0x60
 str r1, [r5, #0x1C]
 li r1, 0x110
 str r1, [r5, #0x20]
'''
AF = '''
 li r0, 0x40010804
 ldr r1, [r0]
 bic r1, r1, #0xFF0
 orr r1, r1, #0xAA0
 str r1, [r0]
'''
def t_heaters():
    d = boot(HEATERS_OFF + END, UPD); d.run_ms(5)
    assert d.heaters.state == {9: 'off', 10: 'off'} and not d.heaters.events('on')
    assert {(p, s) for _, p, s, _ in d.heaters.log} == {(9, 'float'), (10, 'float'), (9, 'off'), (10, 'off')}
    d.power_up(); n = len(d.heaters.log); assert d.heaters.log[-1][2] == 'float'
    print('PASS heaters: floating from each restart until configured, then off; reported apart from "on"')
    gpio = HEATERS_OFF + 'li r0, 0x40010810\n li r1, 0x200\n str r1, [r0]\n li r1, 0x02000000\n str r1, [r0]' + END
    d = boot(gpio, UPD); d.run_ms(5)
    assert [(p, w) for _, p, _, w in d.heaters.events('on')] == [(9, 'gpio high')] and d.heaters.state[9] == 'off'
    print('PASS heaters: a GPIO pulse on PA9 is caught')
    pwm = HEATERS_OFF + TIMER + 'li r1, 0\n str r1, [r5, #0x38]\n str r1, [r5, #0x3C]' + AF
    d = boot(pwm + END, UPD); d.run_ms(5)
    assert d.heaters.state == {9: 'float', 10: 'float'} and not d.heaters.events('on'), d.heaters.log
    moe = '\n li r1, 0x8000\n str r1, [r5, #0x44]\n'
    d = boot(pwm + moe + END, UPD); d.run_ms(5)
    assert d.heaters.state == {9: 'off', 10: 'off'} and not d.heaters.events('on'), d.heaters.log
    d = boot(pwm + moe + 'li r1, 200\n str r1, [r5, #0x3C]' + END, UPD); d.run_ms(5)
    assert d.heaters.state == {9: 'off', 10: 'on'} and {e[1] for e in d.heaters.events('on')} == {10}, d.heaters.log
    print('PASS heaters: timer output counts only with outputs enabled and a non-zero compare')

# ---------------- compatibility with emu.py ----------------
def images():
    return {n: build.image(n) for n in ('learned', 'factory')}

def drive(b):
    """Start the selected chamber with a long press, change screens, send one serial command."""
    d = b.d; trace = []; tx = bytearray()
    d.periph_write[0x40013804] = lambda v: tx.append(v & 0xFF)
    d.on_ms.append(lambda d: trace.append((d.regs.get(0x40012C38, 0), d.regs.get(0x40012C3C, 0), d.lcd.ram)))
    b.run(3000); b.press('chamber', hold=1300, gap=500); b.run(2000)
    b.press('set'); b.press('up'); b.run(6500)
    return trace, bytes(tx)

def state(d):
    return d.flash_image(), bytes(d.mu.mem_read(0x20000000, 0xC00))

def t_compat():
    for name, img in images().items():
        a = harness.Board(img); ta, xa = drive(a)
        b = eb.Board(img, ram_fill=0, erase_us=0, program_us=0); tb, xb = drive(b); b.d.check()
        diff = [i for i, (x, y) in enumerate(zip(ta, tb)) if x != y]
        assert len(ta) == len(tb) and not diff, (name, len(diff), diff[:5])
        assert xa == xb and state(a.d)[0] == state(b.d)[0], (name, 'serial or flash differs')
        pwm = max(max(x[0], x[1]) for x in ta)
        assert pwm > 0 and len({x[2] for x in ta}) > 5 and b.d.flash_ops >= 5, (name, pwm, b.d.flash_ops)
        ram = [hex(0x20000000 + i) for i, (x, y) in enumerate(zip(state(a.d)[1], state(b.d)[1])) if x != y]
        print(f'PASS compat {name}: {len(ta)} ms identical in both emulators (every ms: LCD and heater PWM, '
              f'max {pwm}; all {len(xa)} serial bytes; flash after {b.d.flash_ops} operations). RAM differs at {ram[:6]}')

def t_compat_real():
    """Default settings (RAM pattern, real flash times): the firmware must still work."""
    for name, img in images().items():
        b = eb.Board(img); trace, tx = drive(b); b.d.check()
        assert [c for _, c in b.d.resets] == ['power'], (name, b.d.resets)
        assert max(max(x[0], x[1]) for x in trace) > 0 and b.d.flash_ops >= 5
        assert not b.d.heaters.events('on', 0) or b.d.heaters.events('on')[0][0] > 3000
        if name == 'learned':
            n = len(b.d.serial.tx)
            import dryer_control as uc
            b.d.serial.send(uc.frame('R', 'T', 66)); b.run(600)
            m = re.search(rb'FPR RT66 ([A-Z]+) (-?\d+)', bytes(b.d.serial.tx[n:]))
            assert m and m.group(1) == b'OK' and not b.d.serial.lost, (m, bytes(b.d.serial.tx[n:])[:200], b.d.serial.lost[:3])
        # restart in use: the board models carry on
        for cut in ('software', 'power'):
            if cut == 'power': b.d.power_off(); b.d.run_ms(50); b.d.power_up()
            else: b.d._restart('software')          # as an AIRCR write would
            f = b.d.lcd.frames; b.run(3500)
            assert b.d.lcd.frames > f + 5, (name, cut, b.d.lcd.frames - f)
            screen = b.lcd; b.press('set'); b.run(500); assert b.lcd != screen, (name, cut, 'keys dead')
            b.run(5500)                          # let the menu close
        b.d.check()
        print(f'PASS compat_real {name}: runs with real flash times and unclean RAM; restarts and keys work'
              + ('; serial command answered FPR OK' if name == 'learned' else ''))

SCEN = {n[2:]: f for n, f in list(globals().items()) if n.startswith('t_')}

if __name__ == '__main__':
    want = sys.argv[1:] or list(SCEN)
    for n in want:
        SCEN[n]()
        sys.stdout.flush()
    print('ALL PASSED')
