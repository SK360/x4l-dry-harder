# X4L: Dry Harder - independent tests of the serial updater, written from "update-format.md"
"""python test_updater.py [names]     quick set (about 6 minutes, one process)
python test_updater.py full [names]   everything, including the full power-cut sweeps
python test_updater.py list

Needs DRYER_BACKUP.  Emulator only.  Fixed seeds.  updater.bin is only ever loaded as bytes.

Emulated CPU speed is set to 6000 instructions per ms (8 MHz, about 1.3 clocks an instruction)
instead of emu_boot's 30000.  Emulated time is what the chip's SysTick sees, so timeouts are not
affected; long idle waits run slower still (600) to save wall time.

Every dryer is a Rig, which applies these by itself and on Rig.check():
  no write to page 0 / updater / data pages / spare space, no flash or clock error, no crash,
  no badly sent byte, no heater "on", PA9/PA10 never float after being driven (until the main firmware
  starts), and at every flash operation / main-firmware start:
  main area only touched while "install pending" with a good holding copy, holding area not touched
  then unless an ESP32 is being answered, the record page with the newest entry never erased, and the main firmware only ever started
  whole (one of the allowed images), with 4 blank record entries while on trial.
"""
import gc, os, random, struct, sys, time, traceback, zlib, contextlib
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, '..')]
import build
from keystone import Ks, KS_ARCH_ARM, KS_MODE_THUMB
import emu_boot as eb
import build_updater as bu
import ntc

KS = Ks(KS_ARCH_ARM, KS_MODE_THUMB)
FULL = False
Q_NORMAL, Q_IDLE = 6000, 300

def set_speed(q):
    eb.Q = q; eb.KPU = q / 1000.0; eb.Dryer.INSNS_PER_MS = q
set_speed(Q_NORMAL)

FLASH = 0x08000000
MAIN, MAIN_END = 0x08000800, 0x0800C000
HOLD, HOLDHDR = 0x0800C000, 0x08017800
UPD = 0x08018000
REC = (0x0801D800, 0x0801E000)
DATA_PAGES = 0x0801E800
ENTRY = 0x08000240                       # the factory's start address: "main firmware started"
MAXLEN = 0xB800                          # 47104
BOARD = bytes.fromhex('00112233445566778899aabb')
REQ = struct.pack('<II', 0x55504446, 0xAAAFBBB9)
REQ_AT = 0x20002000
with open(os.path.join(HERE, '..', 'wireless', 'updater.bin'), 'rb') as f: UPDATER = f.read()

PENDING, TRIAL, START, PASSED = 1, 2, 3, 4
T_HELLO, T_BEGIN, T_DATA, T_FINISH, T_INSTALL, T_LEAVE, T_INFO, T_ACK, T_NAK = 1, 2, 3, 4, 5, 6, 0x81, 0x82, 0x83

# ================= CRC, record, files =================
_REV = bytes(int(f'{i:08b}'[::-1], 2) for i in range(256))
def crc(data):
    """CRC-32/MPEG-2, computed through zlib (reflected) by reversing bits."""
    r = zlib.crc32(bytes(data).translate(_REV)) ^ 0xFFFFFFFF
    return int(f'{r:032b}'[::-1], 2)
assert crc(b'123456789') == 0x0376E6E7

def entry(seq, kind, count=0, fwcrc=0):
    body = struct.pack('<IBBHI', seq, kind, count, 0, fwcrc)
    return body + struct.pack('<I', crc(body))

def entries(flash):
    """(page number, slot, raw, valid) for all 256 slots."""
    for p, base in enumerate(REC):
        for i in range(128):
            raw = flash[base - FLASH + 16 * i:base - FLASH + 16 * i + 16]
            yield p, i, raw, raw != b'\xff' * 16 and crc(raw[:12]) == struct.unpack('<I', raw[12:])[0]

def state(flash):
    """Newest valid entry as dict(seq, kind, count, crc, page, slot), or None."""
    best = None
    for p, i, raw, ok in entries(flash):
        if ok:
            seq, kind, count, _, fw = struct.unpack('<IBBHI', raw[:12])
            if best is None or seq > best['seq']:
                best = dict(seq=seq, kind=kind, count=count, crc=fw, page=p, slot=i)
    return best

def blank_after(flash, st):
    """Blank slots after the newest entry, in its page."""
    n = 0
    for i in range(st['slot'] + 1, 128):
        a = REC[st['page']] - FLASH + 16 * i
        n += flash[a:a + 16] == b'\xff' * 16
    return n

def rec_pages(a=(), b=()):
    """{address: bytes} holding the given entries (bytes or None for a blank slot)."""
    out = {}
    for base, lst in zip(REC, (a, b)):
        page = bytearray(b'\xff' * 0x800)
        for i, e in enumerate(lst):
            if e is not None: page[16 * i:16 * i + 16] = e
        out[base] = bytes(page)
    return out

def file_for(fw, page0, board=BOARD, version=b'test', flags=0, rec_ver=1, **over):
    """An update file.  Overrides: magic, hver, hlen, length, fwcrc, pagecrc, hcrc, reserved, body."""
    p = bytearray(page0[:2048]); p[4:8] = struct.pack('<I', 0x08000241)
    h = struct.pack('<4sHH12sIII24sBBH', over.get('magic', b'FPUP'), over.get('hver', 1), over.get('hlen', 64),
                    board, over.get('length', len(fw)), over.get('fwcrc', crc(fw)), over.get('pagecrc', crc(p)),
                    version, rec_ver, flags, over.get('reserved', 0))
    assert len(h) == 60
    return h + struct.pack('<I', over.get('hcrc', crc(h))) + over.get('body', fw)

# ================= real images =================
real = build.image

def fw_of(chip):
    fw = chip[MAIN - FLASH:MAIN_END - FLASH].rstrip(b'\xff')
    return fw + b'\xff' * (-len(fw) % 4)

def region(fw):
    return fw + b'\xff' * (MAIN_END - MAIN - len(fw))

# ================= stand-in firmware =================
def asm(src, at):
    return bytes(KS.asm(src, at)[0])

def li(r, v):
    return f'movw {r}, #{v & 0xFFFF}\n movt {r}, #{v >> 16}\n'

VERSION_AT, FLAG_AT = 0x20000400, 0x20000410      # stand-in writes its id; the test sets flags
F_REQUEST, F_PASS = 0x52455121, 0x50415353
_standins = {}

def standin(ver, how='run', length=0x10C):
    """Main firmware region (from 0x08000800).  how: run nofeed crash pass pass3 heater page0 nonblank
    float.  All but nofeed/crash/pass3 feed the watchdog."""
    key = (ver, how, length)
    if key in _standins: return _standins[key]
    feed = li('r0', 0x40003000) + li('r1', 0xAAAA) + 'str r1, [r0]\n'
    src = li('r0', VERSION_AT) + li('r1', 0xC0DE0000 + ver) + 'str r1, [r0]\n'
    gpio = li('r0', 0x40021018) + 'ldr r1, [r0]\n orr r1, r1, #4\n str r1, [r0]\n'
    unlock = li('r6', 0x40022000) + li('r1', 0x45670123) + 'str r1, [r6, #4]\n' + li('r1', 0xCDEF89AB) + \
        'str r1, [r6, #4]\n movs r1, #1\n str r1, [r6, #0x10]\n'
    if how == 'crash': src += 'udf #0\n'
    elif how == 'nofeed': src += 'stuck:\n b stuck\n'
    elif how == 'heater':
        src += gpio + li('r0', 0x40010810) + li('r1', 0x200) + 'str r1, [r0]\n' + 'loop:\n' + feed + 'b loop\n'
    elif how == 'float':
        src += gpio + li('r0', 0x40010804) + li('r1', 0x44444444) + 'str r1, [r0]\n loop:\n' + feed + 'b loop\n'
    elif how == 'page0':
        src += unlock + li('r2', 0x08000700) + 'movs r3, #0\n str r3, [r2]\n loop:\n' + feed + 'b loop\n'
    elif how == 'nonblank':
        src += unlock + li('r2', 0x08000800) + 'movs r3, #0\n str r3, [r2]\n loop:\n' + feed + 'b loop\n'
    else:
        # run / pass / pass3: wait for flags from the test
        src += 'loop:\n'
        if how != 'pass3': src += feed
        src += li('r0', FLAG_AT) + 'ldr r1, [r0]\n' + li('r2', F_REQUEST) + 'cmp r1, r2\n bne noreq\n' + \
            'movs r1, #0\n str r1, [r0]\n' + li('r0', REQ_AT) + li('r1', 0x55504446) + 'str r1, [r0]\n' + \
            li('r1', 0xAAAFBBB9) + 'str r1, [r0, #4]\n' + li('r0', 0xE000ED0C) + li('r1', 0x05FA0004) + \
            'str r1, [r0]\n stuck:\n b stuck\n noreq:\n'
        if how == 'pass':
            src += li('r2', F_PASS) + 'cmp r1, r2\n bne loop\n movs r1, #0\n str r1, [r0]\n bl passed\n b loop\n'
        elif how == 'pass3':
            src += 'bl newest\n cmp r7, #0\n beq loop\n ldrb r1, [r7, #4]\n cmp r1, #3\n bne loop\n' \
                   'ldrb r1, [r7, #5]\n cmp r1, #3\n bne loop\n bl passed\n alive:\n' + feed + 'b alive\n'
        else:
            src += 'b loop\n'
        if how in ('pass', 'pass3'):
            # newest: r7 = address of the valid entry with the highest sequence number (0 = none)
            src += 'newest:\n push {lr}\n movs r7, #0\n movs r6, #0\n' + li('r4', REC[0]) + \
                'movw r5, #256\n scan:\n ldr r1, [r4]\n cmp r1, r6\n bls nx\n mov r0, r4\n bl crc12\n' \
                'ldr r1, [r4, #12]\n cmp r0, r1\n bne nx\n ldr r6, [r4]\n mov r7, r4\n nx:\n adds r4, #16\n' \
                'subs r5, #1\n bne scan\n pop {pc}\n' \
                'crc12:\n push {r4, r5, lr}\n mov.w r2, #-1\n' + li('r3', 0x04C11DB7) + \
                'movs r1, #12\n cb:\n ldrb r4, [r0], #1\n eor.w r2, r2, r4, lsl #24\n movs r5, #8\n' \
                'cbit:\n lsls r2, r2, #1\n it cs\n eorcs r2, r3\n subs r5, #1\n bne cbit\n subs r1, #1\n' \
                'bne cb\n mov r0, r2\n pop {r4, r5, pc}\n' \
                'passed:\n push {r4, r5, r6, r7, lr}\n bl newest\n cmp r7, #0\n beq pout\n' \
                'ldrb r1, [r7, #4]\n cmp r1, #3\n bne pout\n' \
                'mov r4, r7\n blank:\n adds r4, #16\n ldr r1, [r4]\n ldr r2, [r4, #4]\n ands r1, r2\n' \
                'ldr r2, [r4, #8]\n ands r1, r2\n ldr r2, [r4, #12]\n ands r1, r2\n adds r1, #1\n bne blank\n' + \
                li('r5', 0x20000500) + 'ldr r1, [r7]\n adds r1, #1\n str r1, [r5]\n movs r1, #4\n str r1, [r5, #4]\n' \
                'ldr r1, [r7, #8]\n str r1, [r5, #8]\n mov r0, r5\n bl crc12\n str r0, [r5, #12]\n' + unlock + \
                'ldr r1, [r5]\n str r1, [r4]\n ldr r1, [r5, #4]\n str r1, [r4, #4]\n ldr r1, [r5, #8]\n' \
                'str r1, [r4, #8]\n ldr r1, [r5, #12]\n str r1, [r4, #12]\n movs r1, #0x80\n' \
                'str r1, [r6, #0x10]\n pout:\n pop {r4, r5, r6, r7, pc}\n'
    code = asm(src, MAIN)
    assert len(code) <= length or length < 0x10C, (how, len(code))
    length = max(length, len(code)); length += -length % 4
    rnd = random.Random(f'pad {ver} {length}')
    out = code + bytes(rnd.randrange(255) for _ in range(length - len(code)))
    _standins[key] = out
    return out

def page0():
    p = bytearray(b'\xff' * 2048)
    p[:64] = struct.pack('<16I', 0x20000FB8, 0x08000241, *([0x0800025B] * 14))
    p[0x240:0x250] = asm(li('r0', MAIN + 1) + 'bx r0', ENTRY).ljust(16, b'\xff')
    p[0x25A:0x25C] = b'\xfe\xe7'
    return bytes(p)
PAGE0 = page0()

def chip(fw, extra=(), page=PAGE0, updater=True):
    img = bytearray(b'\xff' * 0x20000)
    img[:len(page)] = page
    img[MAIN - FLASH:MAIN - FLASH + len(fw)] = fw
    img = bytearray(bu.add_updater(bytes(img), UPDATER)) if updater else img
    for a, data in dict(extra).items(): img[a - FLASH:a - FLASH + len(data)] = data
    return bytes(img)

def holding(fw, pg=PAGE0, **over):
    """Holding area contents as after a successful FINISH: {address: bytes}."""
    return {HOLD: fw, HOLDHDR: file_for(fw, pg, **over)[:64]}

# ================= the rig =================
class PowerCut(Exception): pass
class NoAnswer(Exception): pass

class Rig:
    def __init__(self, image, allowed=None, heaters_never=True, crash_ok=False, flash_err_ok=False,
                 erase_us=0, program_us=0, chip_id=BOARD):
        d = self.d = eb.Dryer(image, on_crash='hang', erase_us=erase_us, program_us=program_us, chip_id=chip_id)
        d.protect_updater.append((0x0801A000, 0x0801D7FF))
        self.allowed = None if allowed is None else [region(f) for f in allowed]
        self.heaters_never, self.crash_ok, self.flash_err_ok = heaters_never, crash_ok, flash_err_ok
        self.bad = []; self.starts = []; self.main_on = False; self.rx = bytearray(); self.num = 0
        self.floats = []
        d.at(ENTRY, self._main_start)
        real_restart, real_update, real_op = d._restart, d.heaters.update, d._flash_op
        def restart(cause):
            self.main_on = False; self._fresh = True; self._rx0 = d.serial.qi
            real_restart(cause)
            self._fresh = False
        def update():
            n = len(d.heaters.log)
            real_update()
            for ms, pin, s, why in d.heaters.log[n:]:
                if s == 'on' and (self.heaters_never or not self.main_on):
                    self.bad.append(('heater-on', pin, ms, why))
                if s == 'float' and not self.main_on and not self._fresh:
                    self.bad.append(('heater-float', pin, ms, why))
        def op(kind, a, old, new):
            pc = d._pc()
            if pc >= UPD: self._guard_op(kind, a)
            real_op(kind, a, old, new)
        self._fresh = False; self._rx0 = 0
        d._restart, d.heaters.update, d._flash_op = restart, update, op
        self.real_op = op

    def _guard_op(self, kind, a):
        d = self.d
        if a < MAIN_END and a >= MAIN:
            if kind == 'erase' or not getattr(self, '_maincheck', False):
                self._maincheck = True
                fl = d.flash_image(); st = state(fl)
                if not st or st['kind'] != PENDING:
                    self.bad.append(('main-touched-without-pending', hex(a), d.ms, st))
                else:
                    n = struct.unpack('<I', fl[HOLDHDR - FLASH + 20:HOLDHDR - FLASH + 24])[0]
                    if not (4 <= n <= MAXLEN and crc(fl[HOLD - FLASH:HOLD - FLASH + n]) == st['crc']):
                        self.bad.append(('main-touched-with-bad-holding', hex(a), d.ms, n))
        elif HOLD <= a < UPD:
            st = d.serial.qi == self._rx0 and state(d.flash_image())
            if st and st['kind'] == PENDING: self.bad.append(('holding-written-while-pending', hex(a), d.ms))
        elif kind == 'erase' and REC[0] <= a < DATA_PAGES:
            st = state(d.flash_image())
            if st and REC[st['page']] == a: self.bad.append(('erased-newest-record-page', hex(a), d.ms, st))

    def _main_start(self, d):
        self.main_on = True; self._maincheck = False
        fl = d.flash_image(); st = state(fl)
        main = fl[MAIN - FLASH:MAIN_END - FLASH]
        self.starts.append(dict(ms=d.ms, us=d.now_us, main=main, state=st, wdg=d._wdg_end is not None,
                                regs=dict(d.regs), unlocked=d.fmc_unlocked, sp=d.mu.reg_read(eb.UC_ARM_REG_SP),
                                heat=dict(d.heaters.state), since=d.resets[-1][0]))
        if self.allowed is not None and main not in self.allowed:
            self.bad.append(('MIXTURE-or-wrong-main-started', d.ms, st))
        if d.u32(4) >= UPD and d.heaters.state != {9: 'off', 10: 'off'}:
            self.bad.append(('heaters-not-off-at-start', dict(d.heaters.state)))
        if st and st['kind'] == START:
            if blank_after(fl, st) < 4: self.bad.append(('under-4-blank-entries-on-trial', st, blank_after(fl, st)))
            if d._wdg_end is None: self.bad.append(('trial-start-without-watchdog', st))

    def check(self):
        d = self.d
        probs = list(self.bad)
        for name in ('violations', 'clock_errors') + (() if self.flash_err_ok else ('flash_errors',)) + \
                (() if self.crash_ok else ('crashes',)):
            v = getattr(d, name)
            if v: probs.append((name, len(v), v[:4]))
        if d.serial.tx_bad: probs.append(('badly-sent-bytes', len(d.serial.tx_bad), d.serial.tx_bad[:3]))
        if self.heaters_never and d.heaters.events('on'): probs.append(('heater-on', d.heaters.events('on')[:3]))
        assert not probs, f'safety checks: {probs[:6]}'

    # -------- running --------
    def run(self, ms):
        if not self.d.run_ms(ms): raise PowerCut()

    def idle(self, ms, until=None):
        """Run a quiet stretch at low CPU speed.  True if `until` became true."""
        d = self.d
        assert not d.serial.pending()
        frac = d.used / eb.Q
        set_speed(Q_IDLE); d.used = frac * Q_IDLE
        try:
            if until: return d.run_until(until, ms)
            d.run_ms(ms); return True
        finally:
            frac = d.used / eb.Q
            set_speed(Q_NORMAL); d.used = frac * Q_NORMAL

    def wait_start(self, max_ms, since=None):
        """Wait for a main start after the call (or after start number `since`). Returns it or None."""
        n = len(self.starts) if since is None else since
        d = self.d
        # long waits run at low CPU speed; anything shorter (installs, CRC checks) at full speed
        slow = max_ms > 20000
        d.run_until(lambda: len(self.starts) > n, 1500 if slow else max_ms)
        if len(self.starts) <= n and slow and d.powered:
            self.idle(max_ms - 1500, lambda: len(self.starts) > n)
        if not d.powered: raise PowerCut()
        return self.starts[n] if len(self.starts) > n else None

    def request(self):
        """As the main firmware asking: magic in RAM, then a software reset."""
        self.d.mu.mem_write(REQ_AT, REQ)
        self.d._restart('software')

    def to_updater(self):
        self.request(); self.run(15)

    def power_cycle(self):
        self.d.power_off(); self.d.run_ms(5); self.d.power_up()

    # -------- the ESP32 --------
    def frames(self):
        self.rx += self.d.serial.read()
        out = []
        while True:
            i = self.rx.find(b'\xa5\x5a')
            if i < 0: break
            if len(self.rx) < i + 6: break
            n = struct.unpack_from('<H', self.rx, i + 4)[0]
            if n > 260: self.bad.append(('updater-sent-bad-length', n)); del self.rx[:i + 1]; continue
            if len(self.rx) < i + 10 + n: break
            body = bytes(self.rx[i + 2:i + 6 + n])
            if crc(body) != struct.unpack_from('<I', self.rx, i + 6 + n)[0]:
                self.bad.append(('updater-sent-bad-crc', bytes(self.rx[i:i + 10 + n]).hex()))
            out.append((body[0], body[1], body[4:]))
            del self.rx[:i + 10 + n]
        return out

    def raw(self, data, wait=60, **kw):
        """Send bytes, wait `wait` ms after the last one, return whatever frames came back."""
        self.d.serial.send(data, **kw)
        self.d.run_until(lambda: not self.d.serial.pending(), 200000)
        self.run(wait)
        return self.frames()

    def ask(self, typ, payload=b'', num=None, tries=8, timeout=1000):
        if num is None: self.num = (self.num + 1) & 0xFF; num = self.num
        msg = frame(typ, num, payload)
        for attempt in range(tries):
            self.d.serial.send(msg)
            got = []
            def done():
                got.extend(self.frames()); return bool(got)
            self.d.run_until(done, timeout)
            if not self.d.powered:
                if done(): pass
                else: raise PowerCut()
            if got:
                self.attempts = attempt + 1
                assert len(got) == 1, f'{len(got)} answers to one message: {got}'
                assert got[0][1] == num, f'answer number {got[0][1]} for message number {num}'
                return Answer(*got[0])
        raise NoAnswer(f'no answer to type {typ} after {tries} tries')

    def hello(self, **kw):
        a = self.ask(T_HELLO, **kw)
        assert a.type == T_INFO and len(a.payload) == 24, a
        v = struct.unpack('<BBBB12sII', a.payload)
        return dict(fmt=v[0], ver=v[1], why=v[2], last=v[3], board=v[4], pagecrc=v[5], next=v[6])

    def begin(self, file): return self.ask(T_BEGIN, file[:64])
    def data(self, off, piece): return self.ask(T_DATA, struct.pack('<I', off) + piece)

    def upload(self, file, start=0, finish=True):
        fw = file[64:]
        if start == 0: self.begin(file).ack(0)
        for off in range(start, len(fw), 256):
            self.data(off, fw[off:off + 256]).ack(off + len(fw[off:off + 256]))
        if finish: self.ask(T_FINISH).ack(len(fw))

    def install(self, file, max_ms=8000):
        """INSTALL, then silence until the new firmware starts.  Returns the start."""
        n = len(self.starts)
        self.ask(T_INSTALL, file[24:28]).ack(len(file) - 64)
        self.acked = True
        ntx = len(self.d.serial.tx)
        st = self.wait_start(max_ms, since=n)
        assert st, 'the new firmware did not start after INSTALL'
        assert len(self.d.serial.tx) == ntx, ('updater spoke after INSTALL', bytes(self.d.serial.tx[ntx:]))
        return st

    def leave(self, fw, max_ms=500):
        n = len(self.starts)
        self.ask(T_LEAVE).ack(0)
        return expect_started(self, fw, max_ms, since=n)

    def main(self):
        return self.d.flash_image()[MAIN - FLASH:MAIN_END - FLASH]
    def mainops(self):
        return [o for o in self.d.ops if MAIN <= o[1] < MAIN_END]
    def recops(self):
        return [o for o in self.d.ops if REC[0] <= o[1] < DATA_PAGES]

class Answer:
    def __init__(self, typ, num, payload): self.type, self.num, self.payload = typ, num, payload
    def __repr__(self):
        if self.type == T_NAK and len(self.payload) == 8:
            return f'NAK {self.payload[0]} (wanted {struct.unpack("<I", self.payload[4:])[0]:#x})'
        if self.type == T_ACK and len(self.payload) == 4:
            return f'ACK({struct.unpack("<I", self.payload)[0]:#x})'
        return f'type {self.type:#x} {self.payload.hex()}'
    def ack(self, value):
        assert self.type == T_ACK and self.payload == struct.pack('<I', value), f'wanted ACK({value:#x}), got {self!r}'
        return self
    def nak(self, *reasons, expect=None):
        assert self.type == T_NAK and len(self.payload) == 8, f'wanted NAK, got {self!r}'
        assert self.payload[1:4] == b'\0\0\0', self
        if reasons: assert self.payload[0] in reasons, f'wanted NAK {reasons}, got {self!r}'
        if expect is not None:
            assert struct.unpack('<I', self.payload[4:])[0] == expect, f'wanted offset {expect:#x}, got {self!r}'
        return self
    @property
    def reason(self): return self.payload[0] if self.type == T_NAK else None

def frame(typ, num, payload=b'', length=None):
    body = bytes([typ, num]) + struct.pack('<H', len(payload) if length is None else length) + payload
    return b'\xa5\x5a' + body + struct.pack('<I', crc(body))

# ================= test runner =================
RESULTS = []
def case(name, fn):
    t = time.time()
    try:
        note = fn()
        RESULTS.append((name, True))
        print(f'PASS {name}' + (f': {note}' if note else '') + f'  [{time.time() - t:.0f}s]', flush=True)
    except Exception as e:
        RESULTS.append((name, False))
        where = traceback.extract_tb(e.__traceback__)
        line = next((f.lineno for f in reversed(where) if f.filename.endswith('test_updater.py')), '?')
        msg = str(e) or type(e).__name__
        print(f'FAIL {name}: {type(e).__name__} (line {line}): {msg[:900]}  [{time.time() - t:.0f}s]', flush=True)

def info(text): print('INFO ' + text, flush=True)

# common stand-ins: old is longer than new, so a mixture or leftover shows
def OLD(how='run'): return standin(1, how, 0xA00)
def NEW(how='run', length=0x10C): return standin(2, how, length)

def rig(old=None, extra=(), new=None, **kw):
    old = OLD() if old is None else old
    allowed = [old] + ([] if new is None else [new]) + list(kw.pop('more', []))
    return Rig(chip(old, extra), allowed=allowed, **kw)

def updater_rig(old=None, extra=(), new=None, **kw):
    r = rig(old, extra, new, **kw); r.to_updater(); return r

def expect_started(r, fw, max_ms=5000, since=None):
    s = r.wait_start(max_ms, since)
    assert s, f'main firmware not started within {max_ms} ms (record {state(r.d.flash_image())})'
    assert s['main'] == region(fw), 'the wrong firmware started'
    return s

def records(r):
    return [(struct.unpack('<IBB', raw[:6]), p, i) for p, i, raw, ok in entries(r.d.flash_image()) if ok]

# ================= 1. normal start =================
def drive(img, with_updater, extra=()):
    base = bytearray(img)
    if with_updater: base = bytearray(bu.add_updater(bytes(base), UPDATER))
    for a, data in dict(extra).items(): base[a - FLASH:a - FLASH + len(data)] = data
    r = Rig(bytes(base), allowed=None, heaters_never=False, erase_us=45000, program_us=40)
    d = r.d
    s = r.wait_start(3000, since=0)
    assert s, 'did not start'
    t0 = d.ms; trace = []; codes = []
    def tick(d):
        if (d.ms - t0) % 10 == 0 and codes:
            d.mu.mem_write(0x20000644, struct.pack('<30I', *(codes * 15)))
        v = (d.regs.get(0x40012C38, 0), d.regs.get(0x40012C3C, 0), d.lcd.ram,
             d.heaters.state[9], d.heaters.state[10])
        if not trace or trace[-1][1] != v: trace.append((d.ms - t0, v))
    d.on_ms.append(tick)
    r.run(20)
    tbl = ntc.table(d); codes[:] = [ntc.adc_for_temp(tbl, 28)] * 2
    def press(key, hold, gap):
        d.keys.held = {key}; r.run(hold); d.keys.held = set(); r.run(gap)
    r.run(3000); press('chamber', 1300, 500); r.run(2000)
    press('set', 150, 150); press('up', 150, 150); r.run(6500)
    body = 'RT66'; x = 0
    for c in body.encode(): x ^= c
    d.serial.send(f'!{body}*{x:02X}\n'.encode()); r.run(800)
    r.check()
    return r, trace, bytes(d.serial.tx), t0

def compare(a, b, what):
    ra, ta, xa, _ = a; rb, tb, xb, _ = b
    va = [v for _, v in ta]; vb = [v for _, v in tb]
    assert va == vb, f'{what}: LCD/PWM sequence differs ({len(va)} vs {len(vb)} states; first at ' \
                     f'{next((i for i, (x, y) in enumerate(zip(va, vb)) if x != y), min(len(va), len(vb)))})'
    late = max(abs(x - y) for (x, _), (y, _) in zip(ta, tb))
    assert late <= 3, f'{what}: a screen/PWM change is {late} ms apart'
    assert xa == xb, f'{what}: serial differs: {xa[-80:]!r} / {xb[-80:]!r}'
    fa, fb = ra.d.flash_image(), rb.d.flash_image()
    assert fa[MAIN - FLASH:MAIN_END - FLASH] == fb[MAIN - FLASH:MAIN_END - FLASH], 'main area differs'
    assert fa[DATA_PAGES - FLASH:] == fb[DATA_PAGES - FLASH:], f'{what}: saved settings differ'
    pwm = max(max(v[0], v[1]) for v in va)
    assert pwm > 0 and len({v[2] for v in va}) > 5, 'the script did not exercise the firmware'
    return f'{len(va)} screen/PWM states within {late} ms, {len(xa)} serial bytes, saved data equal'

def t_normal():
    # the real firmware's key debounce counts loops: it needs emu_boot's own speed
    set_speed(30000)
    try: _normal()
    finally: set_speed(Q_NORMAL)

def _normal():
    names = ['learned'] + (['limit', 'factory'] if FULL else [])
    for name in names:
        img = real(name); plain = {}
        def go(extra=(), label=''):
            if 'a' not in plain: plain['a'] = drive(img, False)
            b = drive(img, True, extra)
            rb = b[0]
            assert not rb.recops(), ('record written', rb.recops()[:3])
            if extra:
                want = dict(extra)
                assert all(rb.d.flash_image()[a - FLASH:a - FLASH + len(v)] == v for a, v in want.items())
            return compare(plain['a'], b, label) + f'; main starts {b[0].starts[0]["us"] / 1000:.2f} ms after power-up'
        case(f'normal {name}: same with and without the updater', go)
        if name.endswith('HL4') or FULL:
            fwc = crc(fw_of(img))
            case(f'normal {name}: record holding "Passed"', lambda: go(
                rec_pages([entry(1, PENDING, 0, fwc), entry(2, TRIAL, 0, fwc), entry(3, START, 1, fwc),
                           entry(4, PASSED, 0, fwc)]), 'passed'))

def t_startup():
    def delay():
        out = []
        for label, extra in (('blank record', {}),
                             ('record Passed', rec_pages([entry(1, PASSED)])),
                             ('record pages full', rec_pages([entry(i + 1, PASSED) for i in range(128)],
                                                             [entry(i + 129, PASSED) for i in range(128)]))):
            r = rig(extra=extra)
            st = r.wait_start(1500, since=0)
            assert st, label
            ms = st['us'] / 1000
            out.append(f'{label}: {ms:.2f} ms')
            assert ms < 100, (label, ms)
        return '; '.join(out)
    case('startup: delay added by the updater', delay)
    def floating():
        r = rig(); d = r.d; units = 0
        while d.heaters.state != {9: 'off', 10: 'off'} and units < 100000:
            d._exec(d.pc, 0xFFFFFFFF, 1); d.pc = d.mu.reg_read(eb.UC_ARM_REG_PC) | 1; units += 1
        assert units < 2000, units
        return f'pins float for {units} instructions after a restart (about {units * 1.3 / 8:.0f} us at 8 MHz, ' \
               'not counting the chip\'s own reset time)'
    case('startup: heater float time', floating)
    def chipstate():
        r = rig(); s = expect_started(r, OLD())
        g = s['regs'].get
        assert s['sp'] == 0x20000FB8 and not s['wdg'] and not s['unlocked'], (hex(s['sp']), s['wdg'], s['unlocked'])
        left = {hex(a): hex(v) for a, v in s['regs'].items() if a >= 0xE0000000 and v}
        assert not left, ('core registers changed', left)
        for a, reset in ((0x40021000, 0), (0x40021004, 0), (0x40013800 + 0xC, 0), (0x40013800 + 8, 0),
                         (0x40010004, 0), (0x40010C00, 0x44444444), (0x40010C04, 0x44444444),
                         (0x40010800, 0x44444444), (0x40010C0C, 0), (0x40020008, 0)):
            assert g(a, reset) == reset, ('not as after a restart', hex(a), hex(g(a, reset)))
        ctl = g(0x40010804, 0x44444444)
        assert ctl & 0xFFFFF00F == 0x44444004 and g(eb.RSTSCK, 0) & eb.PORF, (hex(ctl), hex(g(eb.RSTSCK, 0)))
        r.check()
        return f'APB2EN={g(0x40021018, 0):#x} AHBEN={g(0x40021014, 0x14):#x}'
    case('startup: chip as after a restart except PA9/PA10', chipstate)
    def nodog():
        fw = OLD('nofeed')
        for extra in ({}, rec_pages([entry(1, PASSED, 0, crc(fw))])):
            r = rig(old=fw, extra=extra); expect_started(r, fw); r.idle(20000); r.check()
            assert len(r.d.resets) == 1, r.d.resets
    case('startup: no watchdog on a normal or passed start', nodog)
    def setkey():
        for held_ms, waits in ((200, False), (800, False), (1300, True), (60000, True)):
            r = rig(); r.d.keys.held = {'set'}
            r.run(min(held_ms, 1300))
            r.d.keys.held = set()
            if waits:
                assert not r.starts, f'SET held {held_ms} ms: started at {r.starts[0]["ms"]}'
                assert r.hello()['why'] == 2
                r.leave(OLD(), 500)
            else:
                expect_started(r, OLD(), 1500, since=0)
                assert not r.d.serial.tx
            r.check()
    case('startup: SET held for the first second (and shorter presses)', setkey)
    def keylate():
        r = rig(); r.run(150); r.d.keys.held = {'set'}; r.run(1500)
        assert r.starts, 'a press after start-up made it wait'
        r.check()
        return f'started at {r.starts[0]["ms"]} ms'
    case('startup: a press that begins later does not stop a normal start', keylate)
    def reqforms():
        for why, data in (('request', REQ), ('half', REQ[:4] + b'\0\0\0\0'), ('wrong inverse', REQ[:4] + REQ[:4])):
            r = rig(); r.d.mu.mem_write(REQ_AT, data); r.run(20)
            assert bool(r.starts) == (why != 'request'), why
            if why == 'request':
                assert r.hello()['why'] == 1
                assert bytes(r.d.mu.mem_read(REQ_AT, 8)) != REQ, 'request not cleared'
                n = len(r.starts); r.d._restart('software'); expect_started(r, OLD(), 1500, since=n)
            r.check()
    case('startup: RAM request accepted once, only when whole', reqforms)
    def fromfw():
        r = rig(); expect_started(r, OLD())
        r.run(5); r.d.mu.mem_write(FLAG_AT, struct.pack('<I', F_REQUEST)); r.run(10)
        assert [c for _, c in r.d.resets] == ['power', 'software'], r.d.resets
        h = r.hello()
        assert (h['fmt'], h['why'], h['last'], h['board'], h['next']) == (1, 1, 0, BOARD, 0), h
        assert h['pagecrc'] == struct.unpack_from('<I', file_for(OLD(), PAGE0), 28)[0], h
        r.check()
        return f'INFO {h}'
    case('startup: request from a running main firmware; INFO fields', fromfw)

# ================= 2. full update with real images =================
def real_update(oldn, newn, times):
    old, new = real(oldn), real(newn)
    fwo, fwn = fw_of(old), fw_of(new)
    junk = bytes(random.Random(5).randrange(256) for _ in range(0x1000))
    extra = {DATA_PAGES: junk[:0x800], 0x0801F000: junk[0x800:]}
    base = bytearray(bu.add_updater(old, UPDATER))
    for a, v in extra.items(): base[a - FLASH:a - FLASH + len(v)] = v
    r = Rig(bytes(base), allowed=[fwo, fwn], **times)
    r.to_updater()
    f = file_for(fwn, new, version=newn[-12:].encode())
    lat = {}
    def timed(name, fn):
        t = r.d.now_us; a = fn(); lat[name] = max(lat.get(name, 0), (r.d.now_us - t) / 1000)
        assert r.attempts == 1, f'{name} had to be resent {r.attempts - 1} times ({lat[name]:.0f} ms)'
        return a
    h = r.hello(); assert h['pagecrc'] == struct.unpack_from('<I', f, 28)[0], 'INFO page CRC'
    timed('BEGIN', lambda: r.begin(f)).ack(0)
    for off in range(0, len(fwn), 256):
        timed('DATA', lambda: r.data(off, fwn[off:off + 256])).ack(off + len(fwn[off:off + 256]))
    timed('FINISH', lambda: r.ask(T_FINISH)).ack(len(fwn))
    assert r.main() == region(fwo), 'main area changed before INSTALL'
    before = r.d.ms
    r.install(f, 20000)
    fl = r.d.flash_image()
    assert fl[MAIN - FLASH:MAIN_END - FLASH] == region(fwn), 'installed bytes differ from the file'
    assert fl[:0x800] == bytes(base[:0x800]), 'first page changed'
    assert fl[UPD - FLASH:0x1A000] == bytes(base[UPD - FLASH:0x1A000]), 'updater changed'
    assert fl[DATA_PAGES - FLASH:] == bytes(base[DATA_PAGES - FLASH:]), 'data pages changed'
    assert fl[0x1A000:0x1D800] == b'\xff' * 0x3800, 'spare space written'
    st = state(fl); assert st['kind'] == START and st['count'] == 1 and st['crc'] == crc(fwn), st
    assert not r.d.serial.lost, r.d.serial.lost[:3]
    r.check()
    took = r.d.ms - before
    return r, (f'{len(fwn)} bytes; slowest answers ms: ' + ', '.join(f'{k} {v:.0f}' for k, v in lat.items())
               + f'; INSTALL to new start {took} ms')

def t_real():
    pairs = [('learned', 'limit', dict(erase_us=45000, program_us=40))]
    if FULL:
        pairs += [('limit', 'learned', dict()),
                  ('learned', 'factory', dict()),
                  ('factory', 'learned', dict(erase_us=45000, program_us=40))]
    for oldn, newn, times in pairs:
        def go():
            r, note = real_update(oldn, newn, times)
            n = len(r.d.resets)
            r.run(10000)              # normal CPU speed: the real firmware feeds its own watchdog
            assert len(r.d.resets) == n, ('the real firmware was restarted on trial', r.d.resets[n:])
            assert r.d.lcd.ram != bytes(20), 'screen blank'
            r.check()
            return note + '; then ran 10 s on trial with no watchdog restart'
        case(f'real update {oldn[-9:]} -> {newn[-9:]}' + (' (real flash times)' if times else ''), go)
    def maxfile():
        fw = standin(7, 'run', MAXLEN)
        r = updater_rig(new=fw, erase_us=45000, program_us=40)
        f = file_for(fw, PAGE0); lat = {}
        r.hello()
        t = r.d.now_us; r.begin(f).ack(0); lat['BEGIN'] = (r.d.now_us - t) / 1000, r.attempts
        worst = 0
        for off in range(0, len(fw), 256):
            t = r.d.now_us; r.data(off, fw[off:off + 256]).ack(off + 256)
            worst = max(worst, (r.d.now_us - t) / 1000); assert r.attempts == 1, ('DATA resent at', off)
        t = r.d.now_us; r.ask(T_FINISH).ack(len(fw)); lat['FINISH'] = (r.d.now_us - t) / 1000, r.attempts
        t = r.d.ms; r.install(f, 20000); ins = r.d.ms - t
        assert r.main() == region(fw); r.check()
        note = f'47104 bytes, real flash times: BEGIN {lat["BEGIN"][0]:.0f} ms ({lat["BEGIN"][1]} sends), DATA {worst:.0f} ms, ' \
               f'FINISH {lat["FINISH"][0]:.0f} ms ({lat["FINISH"][1]} sends), install {ins} ms'
        assert lat['BEGIN'][1] == 1 and lat['FINISH'][1] == 1, note
        return note
    case('real timing: largest file, every answer within the ESP32\'s 1000 ms', maxfile)
    def slowerase():
        # an ESP32 that resends BEGIN while the updater is still erasing must still get through
        fw = standin(8, 'run', MAXLEN - 0x400)
        r = updater_rig(new=fw, erase_us=150000, program_us=40)
        f = file_for(fw, PAGE0)
        r.begin(f).ack(0)
        first = r.attempts
        r.idle(3000); r.frames(); r.rx.clear()
        r.data(0, fw[:256]).ack(256)
        r.check()
        return f'150 ms page erases: BEGIN answered after {first} sends, DATA then accepted'
    case('real timing: slow page erases (150 ms), BEGIN resent while erasing', slowerase)

# ================= 3. power cuts =================
def session(r, f):
    """From the request to the first start of the new firmware."""
    r.acked = False
    r.hello(); r.upload(f); r.install(f)

def cut_rig(old, new, extra):
    r = rig(old=old, extra=extra, new=new)
    r.d.mu.mem_write(REQ_AT, REQ); r.run(12)
    return r

def allowed_wait(flash):
    st = state(flash)
    return 62000 if st and st['kind'] == START and st['count'] >= 3 else 5000

def recover(r, old, new, acked, cuts=()):
    """Power returns, no ESP32.  `cuts`: further (after, during, seed) cuts during the recoveries."""
    r.d.serial.queue.clear(); r.d.serial.qi = 0; r.d.serial._rx_free = 0; r.rx.clear()
    todo = list(cuts); done = 1
    while True:
        limit = allowed_wait(r.d.flash_image())
        if todo: r.d.cut_power(*todo.pop(0))
        n = len(r.starts)
        r.d.power_up()
        try:
            s = r.wait_start(limit, since=n)
            assert s, f'no firmware started within {limit} ms of power returning; record {state(r.d.flash_image())}'
            r.run(3)
            r.d.cancel_cut()
            break
        except PowerCut:
            done += 1
    if acked: assert s['main'] == region(new), 'INSTALL was acknowledged but the old firmware came back'
    assert not r.d.hung and r.d.u32(VERSION_AT) in (0xC0DE0001, 0xC0DE0002), 'firmware not running'
    return 'new' if s['main'] == region(new) else 'old', done

def one_cut(old, new, f, extra, n, during, seed, more=()):
    r = cut_rig(old, new, extra)
    r.d.cut_power(n - r.d.flash_ops, during=during, seed=seed)
    try:
        session(r, f)
        r.d.cancel_cut()
        r.d.power_off()                   # the cut point is after the last operation
    except PowerCut:
        pass
    got, cycles = recover(r, old, new, r.acked, more)
    r.check()
    return got

def reference(old, new, extra):
    f = file_for(new, PAGE0)
    r = cut_rig(old, new, extra)
    session(r, f); r.check()
    assert r.main() == region(new)
    return f, list(r.d.ops)

def sweep(name, old, new, extra, pick, variants, more=None):
    """Cut at operation index n for each picked n.  variants: [(during, seed)]."""
    f, ops = reference(old, new, extra)
    idx = pick(ops)
    total = len(idx) * len(variants)
    fails = []; cuts = 0; t = time.time(); tally = {'old': 0, 'new': 0}
    for k, n in enumerate(idx):
        for during, seed in variants:
            if during and n >= len(ops): continue
            try: tally[one_cut(old, new, f, extra, n, during, seed)] += 1
            except Exception as e:
                what = ops[n][:2] if n < len(ops) else 'end'
                fails.append((n, what, 'part-way' if during else 'between', seed, f'{type(e).__name__}: {str(e)[:300]}'))
            cuts += 1
            if cuts % 20 == 0: gc.collect()
        if k and k % 50 == 0:
            print(f'  .. {name}: {cuts}/{total} cuts, {len(fails)} failures, {time.time() - t:.0f}s', flush=True)
    CUTS[0] += cuts
    if fails:
        for x in fails[:4]:
            print(f'  cut before/in op {x[0]} {x[1][0]} {x[1][1]:#x} ({x[2]}, seed {x[3]}): {x[4]}'
                  if x[1] != 'end' else f'  cut at end: {x[4]}', flush=True)
        raise AssertionError(f'{len(fails)} of {cuts} cuts failed; first: {fails[0]}')
    return f'{len(ops)} flash operations in the run, {len(idx)} cut points, {cuts} cuts, ended old {tally["old"]} / new {tally["new"]}'

CUTS = [0]
def every(ops): return list(range(len(ops) + 1))

def sampled(step):
    def pick(ops):
        s = set(range(0, len(ops), step)) | {len(ops) - 1, len(ops)}
        s |= {i for i, o in enumerate(ops) if REC[0] <= o[1] < DATA_PAGES}
        # the first and last operation of each run of one kind in one area
        area = lambda o: (o[0], 0 if o[1] < MAIN_END else 1 if o[1] < HOLDHDR else 2 if o[1] < UPD else 3)
        for i in range(1, len(ops)):
            if area(ops[i]) != area(ops[i - 1]): s |= {i - 1, i, min(i + 1, len(ops))}
        return sorted(s)
    return pick

def t_cuts():
    new = NEW()
    if FULL:
        case('cuts: every operation, between and part-way (4 seeds), tiny new firmware',
             lambda: sweep('tiny', OLD(), new, {}, every, [(False, 0)] + [(True, s) for s in (1, 2, 3, 4)]))
        big = NEW(length=0x808)
        case('cuts: every operation, two-page new firmware',
             lambda: sweep('two-page', OLD(), big, {}, every, [(False, 0), (True, 5)]))
    else:
        case('cuts: sampled operations (all record operations), between and part-way',
             lambda: sweep('quick', OLD(), new, {}, sampled(9), [(False, 0), (True, 1)]))

    def install_ops(ops):
        first = next(i for i, o in enumerate(ops) if REC[0] <= o[1] < DATA_PAGES)
        return list(range(first, len(ops) + 1))

    def several(trials, seed, ncuts):
        def go():
            f, ops = reference(OLD(), new, {})
            inst = install_ops(ops)
            rnd = random.Random(seed); fails = []; cuts = 0; t = time.time()
            for k in range(trials):
                n = rnd.choice(inst[:-1])
                more = [(rnd.choice((0, 1, 2, rnd.randrange(12), rnd.randrange(len(inst)))),
                         rnd.random() < 0.5, rnd.randrange(100)) for _ in range(rnd.randint(1, ncuts))]
                during = rnd.random() < 0.5; s = rnd.randrange(100)
                try: one_cut(OLD(), new, f, {}, n, during, s, more)
                except Exception as e: fails.append((n, during, s, more, f'{type(e).__name__}: {str(e)[:300]}'))
                cuts += 1 + len(more)
                if k and k % 50 == 0: print(f'  .. several: {k}/{trials}, {len(fails)} failures, {time.time() - t:.0f}s', flush=True)
            CUTS[0] += cuts
            assert not fails, f'{len(fails)} of {trials} sequences failed; first: {fails[0]}'
            return f'{trials} sequences, up to {cuts} cuts'
        return go
    case('cuts: several cuts in a row (random, install phase)', several(400 if FULL else 25, 11, 6))

    def second():
        f, ops = reference(OLD(), new, {})
        inst = install_ops(ops)
        firsts = inst[::(4 if FULL else 37)]
        seconds = (list(range(0, len(inst), 9)) + list(range(12))) if FULL else [0, 1, 3, 4, 5, 8, 30]
        cuts = 0; fails = []; t = time.time()
        for k, n in enumerate(firsts):
            for m in seconds:
                during = (n + m) % 2 == 0
                try: one_cut(OLD(), new, f, {}, n, False, 0, [(m, during, n + m)])
                except Exception as e: fails.append((n, m, during, f'{type(e).__name__}: {str(e)[:300]}'))
                cuts += 2
            if k and k % 10 == 0: print(f'  .. second cut: {k}/{len(firsts)}, {time.time() - t:.0f}s', flush=True)
        CUTS[0] += cuts
        assert not fails, f'{len(fails)} failed; first: {fails[0]}'
        return f'{cuts // 2} pairs of cuts'
    case('cuts: a second cut during the recovery', second)

    def switching():
        fwo = OLD(); c = crc(fwo)
        out = []; fails = []
        # an update adds 3-4 entries, so 123 entries switches nowhere and 124-128 switch at every place
        fills = range(123, 129) if FULL else (127,)
        for fill in fills:
            for page in (0, 1) if FULL else (fill % 2,):
                # the page in use has `fill` entries; the other one holds older ones (full)
                older = [entry(i + 1, PASSED, 0, c) for i in range(128)]
                cur = [entry(i + 129, PASSED, 0, c) for i in range(fill)]
                extra = rec_pages(cur, older) if page == 0 else rec_pages(older, cur)
                pick = lambda ops: [i for i, o in enumerate(ops) if REC[0] <= o[1] < DATA_PAGES] + \
                                   [i + 1 for i, o in enumerate(ops) if REC[0] <= o[1] < DATA_PAGES]
                try:
                    note = sweep(f'fill {fill} page {page}', fwo, new, extra, lambda ops: sorted(set(pick(ops))),
                                 [(False, 0), (True, 1), (True, 2)])
                    out.append(int(note.split(' cuts')[0].split()[-1]))
                    print(f'  .. switch: fill {fill} page {page}: {out[-1]} cuts', flush=True)
                except AssertionError as e:
                    fails.append((fill, page, str(e)[:500]))
        assert not fails, f'{len(fails)} of {len(fails) + len(out)} record layouts failed; first: {fails[0]}'
        return f'{len(out)} record layouts, {sum(out)} cuts'
    case('cuts: during record page switches', switching)

    def upload_time():
        # power lost at arbitrary moments (not tied to a flash operation), with real flash times
        rnd = random.Random(3); f = file_for(new, PAGE0); n = 40 if FULL else 6
        for k in range(n):
            r = rig(new=new, erase_us=45000, program_us=40)
            r.d.mu.mem_write(REQ_AT, REQ); r.run(12)
            when = r.d.ms + rnd.randrange(1, 2600)
            def cut(d, when=when):
                if d.ms >= when and d.powered: d.on_ms.remove(cut); d.power_off()
            r.d.on_ms.append(cut)
            r.acked = False
            try: session(r, f); r.d.power_off()
            except (PowerCut, NoAnswer):
                if r.d.powered: raise
            if cut in r.d.on_ms: r.d.on_ms.remove(cut)
            recover(r, OLD(), new, r.acked); r.check()
        CUTS[0] += n
        return f'{n} cuts at random times'
    case('cuts: at random moments with real flash times', upload_time)

# ================= 4. record =================
def do_update(r, ver, how='run'):
    fw = standin(ver, how, 0x200)
    r.allowed.append(region(fw))
    f = file_for(fw, PAGE0)
    r.to_updater(); r.hello(); r.upload(f); s = r.install(f)
    assert s['main'] == region(fw) and s['state']['kind'] == START and s['state']['count'] == 1, s['state']
    r.run(2)
    return fw

def pass_trial(r):
    r.run(3); r.d.mu.mem_write(FLAG_AT, struct.pack('<I', F_PASS)); r.run(60)
    st = state(r.d.flash_image()); assert st and st['kind'] == PASSED, st

def t_record():
    fwo = OLD(); c = crc(fwo)
    full_a = [entry(i + 1, PASSED, 0, c) for i in range(128)]
    full_b = [entry(i + 129, PASSED, 0, c) for i in range(128)]
    def update_with(extra, note=''):
        r = rig(extra=extra)
        before = state(r.d.flash_image())
        expect_started(r, fwo)
        fw = do_update(r, 3, 'pass')
        st = state(r.d.flash_image())
        if before: assert st['seq'] > before['seq'], (before, st)
        pass_trial(r)
        r.power_cycle(); s = expect_started(r, fw, 2000, since=len(r.starts))
        assert s['state']['kind'] == PASSED and not s['wdg'], s['state']
        r.check()
    case('record: both pages full (A older)', lambda: update_with(rec_pages(full_a, full_b)))
    case('record: both pages full (B older)', lambda: update_with(rec_pages(full_b, full_a)))
    def garbage(seed, mode):
        rnd = random.Random(seed)
        if mode == 'both':
            return {a: bytes(rnd.randrange(256) for _ in range(0x800)) for a in REC}
        if mode == 'partly-erased':
            page = bytearray(b''.join(full_a))
            for i in range(len(page)):
                page[i] |= sum(1 << b for b in range(8) if rnd.random() < 0.5)
            return {REC[0]: bytes(page), REC[1]: b''.join(full_b)}
        if mode == 'garbage-after-newest':
            out = rec_pages([entry(1, PASSED, 0, c)])
            out[REC[0]] = out[REC[0]][:32] + bytes(rnd.randrange(256) for _ in range(0x800 - 32))
            return out
        if mode == 'sparse':
            return {a: bytes(0xFF if rnd.random() < 0.97 else rnd.randrange(256) for _ in range(0x800)) for a in REC}
        if mode == 'zeros':
            return {a: bytes(0x800) for a in REC}
    for mode in ('both', 'partly-erased', 'garbage-after-newest', 'sparse', 'zeros'):
        case(f'record: {mode} pages, then start and update', lambda: update_with(garbage(17, mode)))
    def damaged_newest():
        old3 = [entry(1, PENDING, 0, c), entry(2, TRIAL, 0, c), entry(3, START, 3, c)]
        for byte in (0, 4, 5, 8, 12, 15):
            bad = bytearray(entry(4, PASSED, 0, c)); bad[byte] ^= 0x10
            r = rig(extra=rec_pages(old3 + [bytes(bad)]))
            r.run(1500); assert not r.starts, 'damaged "Passed" was believed'
            h = r.hello(); assert h['why'] == 3 and h['last'] == 3, h
            r.leave(fwo, 500); r.check()
        for byte in (0, 4, 8, 13):
            bad = bytearray(entry(9, PENDING, 0, c)); bad[byte] ^= 1
            r = rig(extra=rec_pages([entry(8, PASSED, 0, c), bytes(bad)])); expect_started(r, fwo, 1000)
            assert not r.d.ops; r.check()
    case('record: damaged newest entry is skipped', damaged_newest)
    def damaged_old():
        lst = [entry(i + 1, PENDING, 0, c) for i in range(20)]
        for i in (0, 3, 19 - 1): lst[i] = lst[i][:12] + b'\0\0\0\0'
        lst.append(entry(21, START, 3, c))
        lst[5] = None                       # a blank hole before the newest
        r = rig(extra=rec_pages(lst)); r.run(1500)
        assert not r.starts and r.hello()['why'] == 3
        s = r.leave(fwo, 500); r.check()
    case('record: damaged and blank old entries do not matter', damaged_old)
    def highest():
        # state = highest sequence number, wherever it sits
        for a, b, why in (([entry(500, START, 3, c)], [entry(7, PASSED, 0, c)], 3),
                          ([entry(7, PASSED, 0, c)], [entry(500, START, 3, c)], 3),
                          ([None] * 90 + [entry(500, START, 3, c)], full_a[:4], 3),
                          ([entry(600, PASSED, 0, c), entry(500, START, 3, c)], [], None),
                          ([entry(0x00FFFFFF, PASSED, 0, c)], [entry(0x01000000, START, 3, c)], 3)):
            r = rig(extra=rec_pages(a, b)); r.run(1500)
            if why: assert not r.starts and r.hello()['why'] == why, (a[-1:], b[-1:])
            else: assert r.starts, 'did not use the highest sequence number'
            r.check()
    case('record: the highest sequence number counts, in either page', highest)
    def rooms():
        fails = []
        for fill in (range(116, 129) if FULL else (123, 124, 125, 127, 128)):
            r = rig(extra=rec_pages([entry(i + 1, PENDING if i < fill - 1 else PASSED, 0, c) for i in range(fill)]))
            try:
                expect_started(r, fwo)
                fw = do_update(r, 4, 'pass')
                for k in (2, 3):
                    r.power_cycle(); s = expect_started(r, fw, 2000, since=len(r.starts))
                    assert s['state']['count'] == k, s['state']
                pass_trial(r); r.check()
            except Exception as e: fails.append((fill, str(e)[:300]))
        assert not fails, fails[:3]
    case('record: 4 blank entries before each trial start, at every fill level', rooms)
    def many():
        n = 90 if FULL else 14
        r = rig(extra=rec_pages([entry(i + 1, PASSED, 0, c) for i in range(100)]))
        expect_started(r, fwo)
        seq = 100; erases = 0
        for k in range(n):
            fw = do_update(r, 10 + k % 2, 'pass')
            st = state(r.d.flash_image()); assert st['seq'] > seq, (seq, st); seq = st['seq']
            pass_trial(r); seq = state(r.d.flash_image())['seq']
            if k % 20 == 19: print(f'  .. {k + 1} updates, seq {seq}', flush=True)
        r.power_cycle(); s = expect_started(r, fw, 2000, since=len(r.starts)); assert not s['wdg']
        r.check()
        erases = sum(o[0] == 'erase' for o in r.recops())
        return f'{n} updates, sequence {seq}, {erases} record page erases'
    case('record: many updates in succession', many)

# ================= 5. trial =================
def fresh_trial(how, ver=2):
    """A rig in which `how` has just been recorded as installed, not yet started (state: on trial)."""
    fw = standin(ver, how, 0x400 if how in ('pass', 'pass3') else 0x10C)
    r = Rig(chip(fw, rec_pages([entry(1, PENDING, 0, crc(fw)), entry(2, TRIAL, 0, crc(fw))])),
            allowed=[fw], crash_ok=how == 'crash')
    return r, fw

def t_trial():
    def counting():
        r, fw = fresh_trial('run')
        for k in (1, 2, 3):
            s = expect_started(r, fw, 1000, since=len(r.starts) if k > 1 else 0)
            assert (s['state']['kind'], s['state']['count'], s['wdg']) == (START, k, True), s['state']
            r.idle(100); r.power_cycle()
        r.run(1500); assert len(r.starts) == 3, 'no wait at the 4th start'
        h = r.hello(); assert h['why'] == 3 and h['last'] == 3, h
        r.power_cycle(); t0 = r.d.ms
        s = r.wait_start(61000)
        assert s and 59950 <= s['ms'] - t0 <= 60150, (s and s['ms'] - t0)
        assert s['wdg'], 'no watchdog on a start after a failed trial'
        dt = s['ms'] - t0
        r.power_cycle(); t0 = r.d.ms; r.run(1500); assert not r.starts[4:], 'no wait at the 5th start'
        r.check()
        return f'counts 1,2,3; 4th start waited, started anyway after {dt} ms'
    case('trial: starts counted, 60 s wait at the 4th, then start anyway', counting)
    def software():
        r, fw = fresh_trial('run')
        for k in (1, 2, 3):
            s = expect_started(r, fw, 1000, since=k - 1); assert s['state']['count'] == k, s['state']
            r.d._restart('software')
        r.run(1500); assert len(r.starts) == 3
        r.check()
    case('trial: restarts by software count too', software)
    def loop(how):
        r, fw = fresh_trial(how)
        def go():
            s = r.wait_start(1000, since=0); assert s
            ok = r.idle(100000, lambda: len(r.starts) >= 4)
            assert ok, f'{len(r.starts)} starts in 100 s: {r.d.resets}'
            times = [s['ms'] for s in r.starts]
            assert [s['state']['count'] for s in r.starts] == [1, 2, 3, 3], [s['state'] for s in r.starts]
            assert [c for _, c in r.d.resets[1:4]] == ['watchdog'] * 3, r.d.resets
            assert all(7990 <= times[i + 1] - times[i] <= 8100 for i in (0, 1)), times
            assert 67900 <= times[3] - times[2] <= 68200, times
            r.check()
            return f'main starts at ms {times}'
        return go
    case('trial: firmware that hangs is restarted by the watchdog, then the wait', loop('nofeed'))
    case('trial: firmware that crashes at once', loop('crash'))
    def rescue(how):
        def go():
            r, fw = fresh_trial(how)
            r.wait_start(1000, since=0)
            assert r.idle(30000, lambda: r.d.resets[-1][1] == 'watchdog' and len(r.starts) == 3)
            r.idle(9000)
            assert len(r.d.resets) >= 4, r.d.resets
            h = r.hello(); assert h['why'] == 3 and h['last'] == 3 and h['next'] == 0, h
            good = standin(5, 'pass', 0x400); r.allowed.append(region(good)); r.crash_ok = True
            f = file_for(good, PAGE0); r.upload(f); s = r.install(f)
            assert s['state']['count'] == 1, s['state']
            pass_trial(r); r.power_cycle(); expect_started(r, good, 2000, since=len(r.starts)); r.check()
        return go
    case('trial: rescue a hanging firmware with a new file', rescue('nofeed'))
    case('trial: rescue a crashing firmware with a new file', rescue('crash'))
    def writes_passed():
        r, fw = fresh_trial('pass')
        expect_started(r, fw, 1000, since=0); pass_trial(r)
        for _ in range(5):
            r.power_cycle(); s = expect_started(r, fw, 500, since=len(r.starts))
            assert s['state']['kind'] == PASSED and not s['wdg'], s['state']
        r.to_updater(); h = r.hello(); assert h['why'] == 1 and h['last'] == 2, h
        r.leave(fw, 500); r.check()
    case('trial: a firmware that writes "Passed" (INFO last result 2)', writes_passed)
    def third():
        r, fw = fresh_trial('pass3')
        r.wait_start(1000, since=0)
        assert r.idle(30000, lambda: (state(r.d.flash_image()) or {}).get('kind') == PASSED), state(r.d.flash_image())
        r.run(10); r.idle(10000)
        assert [s['state']['count'] for s in r.starts] == [1, 2, 3], [s['state'] for s in r.starts]
        r.power_cycle(); s = expect_started(r, fw, 500, since=len(r.starts))
        assert s['state']['kind'] == PASSED
        r.check()
    case('trial: passes on its 3rd start', third)
    def last_results():
        c = crc(OLD())
        for lst, want in (([], 0), ([entry(1, TRIAL, 0, c)], 1), ([entry(1, TRIAL, 0, c), entry(2, START, 1, c)], 1),
                          ([entry(1, START, 3, c)], 3), ([entry(1, PASSED, 0, c)], 2)):
            r = updater_rig(extra=rec_pages(lst))
            h = r.hello(); assert h['last'] == want and h['why'] == 1, (lst and lst[-1][4:6].hex(), h, want)
            r.check()
    case('trial: INFO last result for each record state', last_results)
    def wait60():
        fw = OLD(); c = crc(fw); extra = rec_pages([entry(1, START, 3, c)])
        r = rig(extra=extra); r.run(10)
        assert r.idle(49000, lambda: bool(r.starts)) is False
        r.hello(); t = r.d.ms
        s = r.wait_start(32000); assert s and 29900 <= s['ms'] - t <= 30100, (s and s['ms'] - t)
        r.check()
        r = rig(extra=extra); r.run(10)
        for _ in range(4): r.hello(); r.idle(25000); assert not r.starts
        s = r.leave(fw, 500); assert s['wdg']
        r.check()
        return 'a HELLO at 49 s moves the start to 30 s later; HELLOs keep it waiting; LEAVE starts it'
    case('trial: the 60 s wait with an ESP32 that speaks late', wait60)
    def leave_on_trial():
        for why in (1, 2):
            r, fw = fresh_trial('run')
            if why == 1: r.to_updater()
            else: r.d.keys.held = {'set'}; r.run(1200); r.d.keys.held = set()
            h = r.hello(); assert h['why'] == why and h['last'] == 1, h
            s = r.leave(fw, 500)
            assert (s['state']['kind'], s['state']['count'], s['wdg']) == (START, 1, True), s['state']
            r.check()
    case('trial: LEAVE while on trial starts it as a counted trial start', leave_on_trial)

# ================= 6. messages =================
def alive(r):
    r.run(70); r.frames(); r.rx.clear()
    h = r.hello(tries=2); return h

def t_messages():
    fw = NEW(length=0x344); f = file_for(fw, PAGE0)
    def crcs():
        r = updater_rig(new=fw)
        msgs = {'HELLO': frame(T_HELLO, 9), 'BEGIN': frame(T_BEGIN, 9, f[:64]),
                'DATA': frame(T_DATA, 9, struct.pack('<I', 0) + fw[:256]), 'FINISH': frame(T_FINISH, 9),
                'INSTALL': frame(T_INSTALL, 9, f[24:28]), 'LEAVE': frame(T_LEAVE, 9)}
        rnd = random.Random(1); n = 0
        for name, m in msgs.items():
            L = len(m)
            spots = sorted(set([0, 1, 2, 3, 4, 5, L - 4, L - 3, L - 2, L - 1] +
                               [rnd.randrange(6, L - 4) for _ in range(12 if FULL else 3) if L > 10]))
            if FULL and name != 'DATA': spots = range(L)
            for i in spots:
                for bit in (0, 7) if FULL else (rnd.randrange(8),):
                    bad = bytearray(m); bad[i] ^= 1 << bit
                    got = r.raw(bytes(bad), wait=65)
                    assert not got, f'{name} with byte {i} bit {bit} damaged was answered: {got}'
                    n += 1
            alive(r)
        assert not r.d.ops and not r.starts, (r.d.ops[:3], len(r.starts))
        r.upload(f); r.check()
        return f'{n} damaged messages, none answered or acted on'
    case('messages: a damaged byte anywhere (every field, CRC)', crcs)
    def lengths():
        r = updater_rig(new=fw)
        for n in (0, 1, 255, 259, 260):
            a = r.ask(0x55, bytes(n)); a.nak(9)
        for n in (261, 262, 512, 4096, 65535):
            got = r.raw(frame(0x55, 3, bytes(min(n, 600)), length=n), wait=120)
            assert not got, (n, got)
            alive(r)
        # a huge length field with nothing behind it must not swallow the next message
        r.raw(b'\xa5\x5a\x01\x00\xff\xff', wait=0)
        assert r.raw(frame(T_HELLO, 4), wait=80), 'message straight after a 65535-byte length lost'
        for t in (0, 7, 0x7F, 0x81, 0x82, 0x83, 0xA5, 0xFF):
            r.ask(t).nak(9)
        assert not r.d.ops; r.check()
    case('messages: lengths 0..260, 261..65535, unknown types', lengths)
    def wrong_type_lengths():
        r = updater_rig(new=fw)
        seen = []
        def noack(t, p, what):
            got = r.raw(frame(t, 33, p), wait=200)
            seen.append(f'{what}: {Answer(*got[0])!r}' if got else f'{what}: silent')
            assert len(got) <= 1 and not (got and got[0][0] == T_ACK), (what, got)
        noack(T_BEGIN, f[:63], 'BEGIN 63'); noack(T_BEGIN, f[:64] + b'\0', 'BEGIN 65'); noack(T_BEGIN, b'', 'BEGIN 0')
        r.data(0, fw[:256]).nak(1)
        r.upload(f, finish=False); r.ask(T_FINISH).ack(len(fw))
        noack(T_INSTALL, f[24:27], 'INSTALL 3'); noack(T_INSTALL, f[24:28] + b'\0', 'INSTALL 5'); noack(T_INSTALL, b'', 'INSTALL 0')
        assert not r.recops() and not r.starts
        got = r.raw(frame(T_HELLO, 1, b'1234')); seen.append(f'HELLO 4: {Answer(*got[0])!r}' if got else 'HELLO 4: silent')
        if not r.starts:
            got = r.raw(frame(T_FINISH, 1, b'1234')); seen.append(f'FINISH 4: {Answer(*got[0])!r}' if got else 'FINISH 4: silent')
        got = r.raw(frame(T_LEAVE, 1, b'1234')); seen.append(f'LEAVE 4: {Answer(*got[0])!r}' if got else 'LEAVE 4: silent')
        assert not r.mainops(); r.check()
        return '; '.join(seen)
    case('messages: wrong payload length for the type is not acted on', wrong_type_lengths)
    def starts():
        r = updater_rig(new=fw)
        boot = (b'ESP-ROM:esp32s3-20210327\r\nBuild:Mar 27 2021\r\nrst:0x1 (POWERON),boot:0x8 (SPI_FAST_FLASH_BOOT)\r\n'
                b'\x1b[0;32m[I][logger:100]: Log initialized\x1b[0m\r\n\xa5\x00\x5a\xff\xfe')
        h = frame(T_HELLO, 77)
        tries = [('A5 + msg', b'\xa5' + h), ('A5 A5 A5 + msg', b'\xa5\xa5\xa5' + h), ('A5 A5 5A', b'\xa5' + h),
                 ('5A A5 + msg', b'\x5a\xa5' + h), ('boot text + msg', boot + h),
                 ('A5 5A, bad length, msg', b'\xa5\x5a\x99\x99\xff\xff' + h),
                 ('A5 5A junk len 3, msg', b'\xa5\x5a\x01\x01\x03\x00' + b'abcdefg' + h),
                 ('A5 5A then msg at once', b'\xa5\x5a' + h),
                 ('A5 5A 01 then msg', b'\xa5\x5a\x01' + h),
                 ('false frame that wholly contains the msg', b'\xa5\x5a\x01\x01\x28\x00' + h + bytes(40)),
                 ('false frame ending inside the msg', b'\xa5\x5a\x01\x01\x04\x00' + b'12' + h),
                 ('false frame containing a false start and the msg', b'\xa5\x5a\x01\x01\x40\x00\xa5\x5a\x00\x00\xff\xff' + h + bytes(60)),
                 ('bad-CRC message right before', h[:-1] + bytes([h[-1] ^ 1]) + h)]
        bad = []
        for what, data in tries:
            got = r.raw(data, wait=150)
            if [(g[0], g[1]) for g in got] != [(T_INFO, 77)]: bad.append((what, [(g[0], g[1]) for g in got]))
            alive(r)
        assert not bad, f'not answered exactly once: {bad}'
        r.check()
        return f'{len(tries)} false starts, each followed by exactly one answer'
    case('messages: false starts and boot text', starts)
    def stalefalse():
        # a false start whose length needs more bytes than ever come: dropped after the 50 ms gap
        r = updater_rig(new=fw)
        got = r.raw(b'\xa5\x5a\x01\x01\x00\x01' + frame(T_HELLO, 5), wait=200)
        h = r.hello(tries=1)
        r.check()
        return f'the message inside the unfinished false frame was {"answered" if got else "dropped (resend needed)"}'
    case('messages: an unfinished false frame is dropped after a gap', stalefalse)
    def gaps():
        r = updater_rig(new=fw)
        msgs = [frame(T_HELLO, 1), frame(T_DATA, 2, struct.pack('<I', 0) + fw[:256])]
        for m in msgs:
            for cut in (1, 2, 4, 6, len(m) - 5, len(m) - 1):
                for gap, want in ((30, 1), (48, 1), (53, 0), (80, 0)):
                    r.d.serial.send(m[:cut]); r.d.serial.send(m[cut:], delay_ms=len(m[:cut]) * 0.0868 + gap)
                    r.d.run_until(lambda: not r.d.serial.pending(), 2000); r.run(90)
                    got = r.frames()
                    assert len(got) == want, f'gap {gap} ms after byte {cut} of {len(m)}: {len(got)} answers'
                    alive(r)
        r.d.serial.send(frame(T_HELLO, 8), gap_us=30000); r.d.run_until(lambda: not r.d.serial.pending(), 2000)
        r.run(60); got = r.frames()
        assert len(got) == 1, f'message with 30 ms between all bytes: {got}'
        r.check()
    case('messages: gaps inside a message (under and over 50 ms)', gaps)
    def boot_in_upload():
        big = NEW(length=0x900); g = file_for(big, PAGE0)
        r = updater_rig(new=big)
        noise = [b'ESP-ROM:esp32s3\r\nrst:0x3 (RTC_SW_SYS_RST)\r\n', b'\xa5', b'\xa5\x5a', b'\x00' * 30, b'\xff' * 300,
                 b'\xa5\x5a\x03\x07\x04\x01abc']
        r.raw(noise[0]); r.begin(g).ack(0)
        for k, off in enumerate(range(0, len(big), 256)):
            r.d.serial.send(noise[k % len(noise)])
            r.data(off, big[off:off + 256]).ack(off + len(big[off:off + 256]))
        r.d.serial.send(noise[0]); r.ask(T_FINISH).ack(len(big))
        r.d.serial.send(noise[5]); r.install(g); assert r.main() == region(big); r.check()
    case('messages: ESP32 text and junk during an upload', boot_in_upload)
    def baud():
        r = updater_rig(new=fw)
        r.d.serial.send(bytes(range(256)) * 2, baud=74880); r.run(150); r.frames(); r.rx.clear()
        r.hello(); r.upload(f); r.check()
    case('messages: bytes at the wrong speed, then normal', baud)
    def order():
        r = updater_rig(new=fw)
        r.data(0, fw[:256]).nak(1); r.ask(T_FINISH).nak(1); r.ask(T_INSTALL, f[24:28]).nak(1)
        r.begin(f).ack(0); r.begin(f).ack(0); r.ask(T_FINISH).nak(1); r.ask(T_INSTALL, f[24:28]).nak(1)
        assert r.hello()['next'] == 0
        r.data(256, fw[256:512]).nak(6, expect=0)
        r.data(0, fw[:256]).ack(256); assert r.hello()['next'] == 256
        r.data(0, fw[:256]).ack(256); r.data(0, fw[:256]).ack(256)
        r.data(0, bytes(256)).nak(6, expect=256)
        r.data(0, fw[:255] + bytes([fw[255] ^ 1]) + b'').nak(6, expect=256)
        r.data(512, fw[512:768]).nak(6, expect=256)
        r.ask(T_FINISH).nak(1); r.ask(T_INSTALL, f[24:28]).nak(1)
        r.data(256, fw[256:512]).ack(512)
        # second BEGIN, different header, half way
        other = NEW(length=0x300); g = file_for(other, PAGE0, version=b'other')
        r.allowed.append(region(other))
        r.begin(g).ack(0); assert r.hello()['next'] == 0
        r.data(512, other[512:]).nak(6, expect=0)
        r.data(0, other[:256]).ack(256)
        # same header again after DATA: starts over
        r.begin(g).ack(0); assert r.hello()['next'] == 0, 'BEGIN after DATA did not start over'
        r.data(256, other[256:512]).nak(6, expect=0)
        r.begin(f).ack(0)
        for off in range(0, len(fw), 256): r.data(off, fw[off:off + 256]).ack(off + len(fw[off:off + 256]))
        r.ask(T_INSTALL, f[24:28]).nak(1)
        r.ask(T_FINISH).ack(len(fw)); r.ask(T_FINISH).ack(len(fw))
        r.data(0, fw[:256]).ack(256)
        r.data(len(fw), bytes(4)).nak(6)
        for c in (b'\0\0\0\0', bytes([f[24] ^ 1]) + f[25:28]):
            a = r.ask(T_INSTALL, c); a.nak()
        assert not r.recops() and not r.mainops() and not r.starts
        s = r.install(f); assert r.main() == region(fw); r.check()
        return f'INSTALL with a wrong CRC answered {a!r}'
    case('messages: wrong order, repeats, BEGIN again, FINISH twice, wrong INSTALL', order)
    def offsets():
        r = updater_rig(new=fw)
        r.begin(f).ack(0)
        def refused(off, piece, *reasons, want=None):
            a = r.data(off, piece); a.nak(*reasons, expect=want)
        for off in (1, 4, 128, 255, 257, 0x100 - 4, 0x10000, 0xB800, 0xBC00, 0x80000000, 0xFFFFFF00, 0xFFFFFFFC, 0xFFFFFFFF):
            refused(off, fw[:256], 6, want=0)
        for n in (0, 1, 3, 4, 252, 255):
            a = r.data(0, fw[:n]); assert a.type == T_NAK, f'short piece of {n} bytes that is not the last: {a!r}'
            assert r.hello()['next'] == 0
        r.data(0, fw[:256]).ack(256); r.data(256, fw[256:512]).ack(512); r.data(512, fw[512:768]).ack(768)
        last = fw[768:]
        for piece in (fw[768:768 + 256], last + bytes(4), last[:-4], last[:-1], last + b'\0', b''):
            if piece == last: continue
            a = r.data(768, piece); assert a.type == T_NAK, f'last piece of {len(piece)} bytes (right: {len(last)}): {a!r}'
        for off in (0xFFFFFF00, 0xFFFFFFFC, 0x7FFFFF00, 0x100000000 - 0xC000, len(fw), len(fw) + 256 - len(fw) % 256):
            a = r.data(off, fw[:256]); assert a.type == T_NAK, (hex(off), a)
        for n in (0, 1, 2, 3):          # DATA too short to even hold an offset
            got = r.raw(frame(T_DATA, 4, bytes(n)), wait=100)
            assert not (got and got[0][0] == T_ACK), (n, got)
        assert r.hello()['next'] == 768, r.hello()
        r.data(768, last).ack(len(fw)); r.ask(T_FINISH).ack(len(fw))
        for off in (len(fw), 0xFFFFFFFC):
            a = r.data(off, fw[:256]); assert a.type == T_NAK, (hex(off), a)
        r.install(f); assert r.main() == region(fw); r.check()
    case('messages: bad offsets, wrong piece lengths, DATA past the end', offsets)
    def before_begin():
        r = updater_rig(new=fw)
        for off in (0, 0xFFFFFF00, 0x400):
            r.data(off, bytes(256)).nak(1)
        r.ask(T_FINISH).nak(1); r.ask(T_INSTALL, bytes(4)).nak(1)
        r.hello(); r.leave(OLD(), 500)
        assert not r.d.ops; r.check()
    case('messages: everything before BEGIN', before_begin)
    def nums():
        r = updater_rig(new=fw)
        r.ask(T_HELLO, num=0); r.ask(T_BEGIN, f[:64], num=0).ack(0)
        for off in range(0, len(fw), 256):
            r.ask(T_DATA, struct.pack('<I', off) + fw[off:off + 256], num=0).ack(off + len(fw[off:off + 256]))
        r.ask(T_FINISH, num=0).ack(len(fw)); r.hello(num=255)
        r.ask(T_INSTALL, f[24:28], num=0).ack(len(fw)); r.wait_start(5000); r.check()
    case('messages: the same number on every message', nums)
    def leave_stages():
        big = NEW(length=0x380); g = file_for(big, PAGE0)
        for stage in range(5):
            r = updater_rig(new=big)
            if stage >= 1: r.hello()
            if stage >= 2: r.begin(g).ack(0)
            if stage >= 3: r.data(0, big[:256]).ack(256)
            if stage == 4: r.upload(g, start=256)
            s = r.leave(OLD(), 300)
            assert not r.mainops() and not r.recops(), (stage, r.d.ops[:3])
            r.run(20); assert len(r.starts) == 1
            r.to_updater(); assert r.hello()['next'] == 0
            if stage >= 2:
                a = r.ask(T_INSTALL, g[24:28]); a.nak(1)
            r.check()
    case('messages: LEAVE at every stage', leave_stages)
    def timeouts():
        big = NEW(length=0x380); g = file_for(big, PAGE0); out = []
        for stage, label in enumerate(('no message', 'HELLO', 'BEGIN', 'DATA', 'FINISH')):
            if not FULL and stage not in (0, 3): continue
            r = updater_rig(new=big); t = r.d.ms - 15
            if stage >= 1: r.hello(); t = r.d.ms
            if stage >= 2: r.begin(g).ack(0); t = r.d.ms
            if stage >= 3: r.data(0, big[:256]).ack(256); t = r.d.ms
            if stage == 4: r.upload(g, start=256); t = r.d.ms
            r.rx.clear()
            assert r.idle(29800, lambda: bool(r.starts)) is False, f'{label}: started early at {r.d.ms - t} ms'
            s = r.wait_start(600); assert s, f'{label}: not started after 30.4 s'
            out.append(f'{label} {s["ms"] - t}')
            assert s['main'] == region(OLD()) and not r.mainops() and not r.recops()
            r.run(20); assert len(r.starts) == 1
            r.check()
        return 'ms from last message to start: ' + ', '.join(out)
    case('messages: 30 s timeout at each stage', timeouts)
    def junk_does_not_hold():
        r = updater_rig(); r.hello(); t = r.d.ms
        bad = bytearray(frame(T_HELLO, 1)); bad[-1] ^= 1
        while r.d.ms - t < 27000:
            r.idle(2000); r.raw(bytes(bad) + b'ESP32 text\r\n\xa5\x5a', wait=5)
        assert not r.starts
        assert r.wait_start(2000), 'invalid messages kept it waiting'
        assert r.starts[0]['ms'] - t <= 30150, r.starts[0]['ms'] - t
        r.check()
    case('messages: invalid messages do not restart the 30 s', junk_does_not_hold)
    def keeps():
        r = updater_rig(new=fw); r.begin(f).ack(0)
        for k in range(5 if FULL else 2): r.idle(28000); r.hello()
        assert not r.starts; r.upload(f); r.check()
        return f'kept waiting {28 * (5 if FULL else 2)} s'
    case('messages: an ESP32 that keeps talking keeps it waiting', keeps)
    for seed in ((101, 202, 303) if FULL else (101,)):
        case(f'messages: random fuzzing, seed {seed}', lambda: fuzz(seed, 3000 if FULL else 350, fw, f))

def fuzz(seed, count, fw, f):
    rnd = random.Random(seed)
    r = updater_rig(new=fw)
    rb = lambda n: bytes(rnd.randrange(256) for _ in range(n))
    answered = valid = noise = 0; began = False
    def near():
        return rnd.choice([0, 256, 512, 768, len(fw), 4, 0xFFFFFFFC, 0xFFFFFF00, rnd.randrange(1 << 32), 256 * rnd.randrange(400)])
    for i in range(count):
        k = rnd.random()
        if len(r.starts): raise AssertionError(f'left the updater at message {i}')
        if k < 0.25:
            blob = rb(rnd.choice([1, 2, 5, 20, 80, 300]))
            if rnd.random() < 0.5: blob = b'\xa5\x5a' + blob
            noise += 1
            got = r.raw(blob, wait=rnd.choice([0, 0, 60]))
            for t, num, p in got:
                assert t in (T_INFO, T_NAK, T_ACK), (t, p)
            continue
        typ = rnd.choice([1, 2, 3, 3, 3, 4, 5, 9, rnd.randrange(7, 256)])
        if typ == 2:
            h = bytearray(f[:64])
            mode = rnd.randrange(3)
            if mode == 0: h = bytearray(rb(64))
            elif mode == 1:
                h[rnd.randrange(60)] ^= 1 << rnd.randrange(8); h[60:] = struct.pack('<I', crc(h[:60]))
                if h[20:56] != f[20:56] or h[:20] != f[:20]: pass
                if 32 <= next(i for i in range(60) if h[i] != f[i]) : h = bytearray(f[:64])
            payload = bytes(h)
        elif typ == 3:
            off = near(); n = rnd.choice([0, 4, 252, 256, rnd.randrange(257)])
            piece = fw[off:off + n] if off < len(fw) and rnd.random() < 0.6 else rb(n)
            payload = struct.pack('<I', off) + piece
        elif typ == 5: payload = rnd.choice([rb(4), rb(rnd.randrange(8))])
        else: payload = rb(rnd.choice([0, 0, 0, 1, 4, 100, 260]))
        num = rnd.randrange(256)
        msg = frame(typ, num, payload)
        damaged = rnd.random() < 0.15
        if damaged:
            m = bytearray(msg); j = rnd.randrange(len(m)); m[j] ^= 1 << rnd.randrange(8); msg = bytes(m)
        r.run(2)
        if damaged:
            got = r.raw(msg, wait=60); assert not got, (i, 'damaged message answered', got)
            continue
        # INSTALL right after a complete transfer with the right CRC would be a real install: never sent here
        valid += 1
        got = r.raw(msg, wait=8)
        if not got: r.run(400); got = r.frames()
        assert len(got) == 1 and got[0][1] == num, f'message {i} (type {typ}, {len(payload)} bytes) answered {got}'
        answered += 1
        t, _, p = got[0]
        assert t == {1: T_INFO}.get(typ, t) and t in (T_INFO, T_ACK, T_NAK), (typ, t)
        if typ not in range(1, 7): assert t == T_NAK and p[0] == 9, (typ, Answer(*got[0]))
        if typ == 5: assert t == T_NAK, (i, 'INSTALL with a random CRC', Answer(*got[0]))
        if i and i % 1000 == 0: print(f'  .. fuzz {seed}: {i}/{count}', flush=True)
    assert not r.mainops() and not r.recops(), r.d.ops[:4]
    r.run(80); r.frames(); r.rx.clear()
    r.upload(f); r.install(f); assert r.main() == region(fw); r.check()
    return f'{valid} valid messages each answered once, {noise} noise blobs, then a normal update worked'

# ================= 7. files =================
def t_files():
    fw = NEW(length=0x208)
    good = file_for(fw, PAGE0)
    r = updater_rig(new=fw)
    def refused(name, f, reasons):
        def go():
            if r.starts: r.starts.clear(); r.to_updater()
            a = r.begin(f); a.nak(*reasons)
            r.data(0, fw[:256]).nak(1, 6)
            r.ask(T_FINISH).nak(1); r.ask(T_INSTALL, f[24:28]).nak(1)
            assert not r.mainops() and not r.recops() and r.main() == region(OLD()), r.d.ops[-3:]
            r.check()
            return f'{a!r}'
        case(f'files: {name} refused', go)
    F = lambda **kw: file_for(fw, PAGE0, **kw)
    for name, m in (('magic FPUQ', b'FPUQ'), ('magic zeros', bytes(4)), ('magic PUPF', b'PUPF')):
        refused(name, F(magic=m), (2,))
    for v in (0, 2, 0x101): refused(f'header version {v}', F(hver=v), (2,))
    for v in (0, 60, 63, 65, 68, 0x140): refused(f'header length {v}', F(hlen=v), (2,))
    for i in range(12) if FULL else (0, 5, 11):
        refused(f'board ID byte {i} different', F(board=BOARD[:i] + bytes([BOARD[i] ^ 1]) + BOARD[i + 1:]), (3,))
    for n in (0, 1, 2, 3, 5, 0x207): refused(f'length {n}', F(length=n), (2, 4) if n == 0 else (2,))
    for n in (47108, 49152, 0x10000, 0x80000000, 0xFFFFFFFC):
        refused(f'length {n:#x}', F(length=n), (4, 2))
    other = bytearray(PAGE0); other[0x300] ^= 1
    refused('changed first page', file_for(fw, bytes(other)), (5,))
    p = bytearray(PAGE0); p[4:8] = struct.pack('<I', struct.unpack_from('<I', UPDATER, 4)[0])
    refused('first-page CRC taken with the updater\'s start address', F(pagecrc=crc(p)), (5,))
    refused('header CRC wrong', F(hcrc=crc(good[:60]) ^ 1), (2,))
    refused('version text with no zero', file_for(fw, PAGE0, version=b'x' * 24), (2,))
    def reserved():
        out = []
        for name, f in (('flags 0x04', F(flags=4)), ('flags 0xFF', F(flags=0xFF)), ('reserved 0x1234', F(reserved=0x1234)),
                        ('record version 9', F(rec_ver=9))):
            if r.starts: r.starts.clear(); r.to_updater()
            out.append(f'{name}: {r.begin(f)!r}')
        r.check(); return '; '.join(out)
    case('files: reserved bits and record version (observed, specification silent)', reserved)
    def badfw():
        for bad in (file_for(fw, PAGE0, fwcrc=crc(fw) ^ 0x80000000),
                    file_for(fw, PAGE0, body=fw[:-1] + bytes([fw[-1] ^ 1]))):
            x = updater_rig(new=fw)
            x.begin(bad).ack(0)
            for off in range(0, len(fw), 256): x.data(off, bad[64 + off:64 + off + 256]).ack(off + len(bad[64 + off:64 + off + 256]))
            x.ask(T_FINISH).nak(8)
            a = x.ask(T_INSTALL, bad[24:28]); a.nak(1)
            a = x.ask(T_INSTALL, struct.pack('<I', crc(bad[64:]))); a.nak(1)
            assert not x.mainops() and not x.recops()
            assert x.d.flash_image()[HOLDHDR - FLASH:HOLDHDR - FLASH + 64] == b'\xff' * 64, 'header written for a bad file'
            x.upload(good); x.install(good); assert x.main() == region(fw); x.check()
    case('files: firmware not matching its CRC: NAK 8 at FINISH, then BEGIN again works', badfw)
    for n in (4, 8, 256, 260, 47100, 47104):
        if not FULL and n in (8, 256): continue
        def go():
            body = (b'\xfe\xe7\xfe\xe7' + bytes(random.Random(n).randrange(256) for _ in range(n)))[:n] \
                if n < 16 else standin(9, 'run', n)
            assert len(body) == n
            x = updater_rig(new=body, crash_ok=n < 16)
            f = file_for(body, PAGE0)
            x.upload(f); x.install(f, 20000)
            assert x.main() == region(body), 'installed bytes differ'
            fl = x.d.flash_image()
            assert fl[:0x800] == chip(OLD())[:0x800] and fl[UPD - FLASH:0x1A000] == chip(OLD())[UPD - FLASH:0x1A000]
            x.check()
        case(f'files: length {n} accepted and installed exactly', go)

# ================= 8. holding area =================
def t_holding():
    fw = NEW(length=0xA10); c = crc(fw)
    good = file_for(fw, PAGE0)
    pend = rec_pages([entry(1, PENDING, 0, c)])
    def flip(data, i): return data[:i] + bytes([data[i] ^ 1]) + data[i + 1:]
    def with_hold(h):
        e = dict(pend); e.update(h); return e
    hdr = good[:64]
    def rehdr(i, v):
        h = bytearray(hdr[:60]); h[i:i + len(v)] = v; return bytes(h) + struct.pack('<I', crc(h))
    variants = {
        'first byte damaged': {HOLD: flip(fw, 0), HOLDHDR: hdr},
        'last byte damaged': {HOLD: flip(fw, len(fw) - 1), HOLDHDR: hdr},
        'a page blank': {HOLD: fw[:0x800] + b'\xff' * (len(fw) - 0x800), HOLDHDR: hdr},
        'all blank': {},
        'header missing': {HOLD: fw},
        'header CRC wrong': {HOLD: fw, HOLDHDR: flip(hdr, 63)},
        'header damaged': {HOLD: fw, HOLDHDR: flip(hdr, 25)},
        'pending CRC differs from the held header': 'pcrc',
        'header length 0': {HOLD: fw, HOLDHDR: rehdr(20, bytes(4))},
        'header length 47108': {HOLD: fw, HOLDHDR: rehdr(20, struct.pack('<I', 47108))},
        'header length 0xFFFFFFFC': {HOLD: fw, HOLDHDR: rehdr(20, b'\xfc\xff\xff\xff')},
        'header for another board': {HOLD: fw, HOLDHDR: rehdr(8, bytes(12))},
        'header with another first page': {HOLD: fw, HOLDHDR: rehdr(28, bytes(4))},
    }
    for name, h in variants.items():
        def go():
            if h == 'pcrc':
                extra = rec_pages([entry(1, PENDING, 0, c ^ 1)]); extra.update(holding(fw))
            else: extra = with_hold(h)
            r = rig(extra=extra, new=fw)
            r.run(20)
            assert not r.starts, 'started the main firmware although an install is pending with a bad holding area'
            assert r.hello()['why'] == 4
            r.ask(T_LEAVE).nak(1)
            if name == 'first byte damaged' or FULL:
                assert r.idle(95000, lambda: bool(r.starts)) is False, 'started by itself'
                assert r.hello()['why'] == 4
                r.power_cycle(); r.run(20)
                assert r.idle(65000, lambda: bool(r.starts)) is False, 'started by itself after a power cycle'
                assert r.hello()['why'] == 4
            r.ask(T_INSTALL, good[24:28]).nak(1)
            assert not r.mainops(), r.mainops()[:3]
            other = NEW(length=0x300); r.allowed.append(region(other))
            g = file_for(other, PAGE0)
            r.upload(g)
            s = r.install(g); assert r.main() == region(other) and s['state']['count'] == 1
            r.check()
        case(f'holding: pending, {name}: waits, refuses LEAVE, recovers', go)
    def leave_after_upload():
        r = rig(extra=pend, new=fw); r.run(20)
        other = NEW(length=0x300); r.allowed.append(region(other)); g = file_for(other, PAGE0)
        r.begin(g).ack(0); r.ask(T_LEAVE).nak(1)
        r.upload(g); r.ask(T_LEAVE).nak(1)
        r.power_cycle(); r.run(20); assert not r.starts, 'started mid-recovery'
        r.check()
    case('holding: pending with a bad copy: LEAVE still refused during and after an upload', leave_after_upload)
    def good_pending():
        for extra_setup, label in ((None, 'plain'), ('set', 'SET held'), ('req', 'request')):
            e = dict(pend); e.update(holding(fw))
            r = rig(extra=e, new=fw)
            if extra_setup == 'set': r.d.keys.held = {'set'}
            if extra_setup == 'req': r.d.mu.mem_write(REQ_AT, REQ)
            if extra_setup == 'set':
                r.run(400); r.d.keys.held = set()
            s = expect_started(r, fw, 3000, since=0)
            assert s['state']['kind'] == START and s['state']['count'] == 1, s['state']
            assert not r.d.serial.tx; r.check()
    case('holding: pending with a good copy installs (also with SET held or a request)', good_pending)

# ================= 9. flash faults =================
def inject(r, programs=(), erases=(), times=10**9, flag=False):
    """Words that keep a bit set when programmed, pages that do not erase fully."""
    d = r.d; inner = d._flash_op; left = dict.fromkeys(list(programs) + list(erases), times)
    r.hits = []
    def op(kind, a, old, new):
        table = programs if kind == 'program' else erases
        if a in table and left[a] > 0:
            if kind == 'program':
                v = bytearray(new)
                for i in range(len(v)):
                    stuck = ~v[i] & 0xFF
                    if stuck: v[i] |= stuck & -stuck; break
                if bytes(v) != new: left[a] -= 1; r.hits.append((kind, a, d.ms)); new = bytes(v)
            else:
                left[a] -= 1; r.hits.append((kind, a, d.ms)); new = new[:64] + b'\x00' + new[65:]
            if flag: d.regs[eb.FMC_STAT] = d.regs.get(eb.FMC_STAT, 0) | eb.PGERR
        inner(kind, a, old, new)
    d._flash_op = op

def t_faults():
    fw = NEW(length=0xA10); f = file_for(fw, PAGE0)
    old = standin(1, 'run', 0x1200)
    def hold_word(times, flag):
        def go():
            r = updater_rig(old=old, new=fw, flash_err_ok=True)
            inject(r, programs={HOLD + 0x904}, times=times, flag=flag)
            r.begin(f).ack(0)
            off = 0; naks = []
            while off < len(fw):
                a = r.data(off, fw[off:off + 256])
                if a.type == T_ACK: off += len(fw[off:off + 256]); continue
                a.nak(7); back = struct.unpack('<I', a.payload[4:])[0]; naks.append(back)
                assert back == 0x800, f'NAK 7 for a word at 0x904 asks for offset {back:#x}, not the start of its page'
                off = back
                if len(naks) > 3: break
            assert naks, 'the fault was not reported'
            if times == 1:
                assert len(naks) == 1, naks
                r.ask(T_FINISH).ack(len(fw)); r.install(f); assert r.main() == region(fw)
            else:
                assert off < len(fw)
                a = r.ask(T_FINISH); a.nak()
                r.ask(T_INSTALL, f[24:28]).nak(1); r.leave(old, 500)
                assert not r.mainops() and not r.recops()
            r.check()
        return go
    for flag in (False, True):
        tag = 'with PGERR' if flag else 'silent'
        case(f'faults: holding word fails once ({tag}): NAK 7, resend the page, finishes', hold_word(1, flag))
        case(f'faults: holding word always fails ({tag}): NAK 7, never installed', hold_word(10**9, flag))
    def hold_erase(addr, times):
        def go():
            r = updater_rig(old=old, new=fw, flash_err_ok=True, extra={HOLD: b'\x5a' * 0x1000, HOLDHDR: b'\x5a' * 64})
            inject(r, erases={addr}, times=times)
            f2 = f; seen = []
            for attempt in range(3):
                a = r.begin(f2); seen.append(repr(a))
                if a.type != T_ACK: a.nak(7); continue
                off = 0; n = 0
                while off < len(fw) and n < 12:
                    a = r.data(off, fw[off:off + 256]); n += 1
                    if a.type == T_ACK: off += len(fw[off:off + 256])
                    else: a.nak(7); seen.append(repr(a)); off = struct.unpack('<I', a.payload[4:])[0]
                if off < len(fw): continue
                a = r.ask(T_FINISH); seen.append(repr(a))
                if a.type == T_ACK: break
                a.nak(7, 8)
            else:
                a = None
            assert r.hits, 'the page was never erased'
            if times == 1:
                assert a is not None and a.type == T_ACK, f'did not recover: {seen}'
                r.install(f); assert r.main() == region(fw)
            else:
                assert a is None, f'accepted on a page that will not erase: {seen}'
                r.leave(old, 500)
            r.check()
            return ', '.join(seen[:5])
        return go
    for addr, name in ((HOLD, 'first holding page'), (HOLD + 0x800, 'second holding page'), (HOLDHDR, 'header page')):
        case(f'faults: {name} fails to erase once, recovers', hold_erase(addr, 1))
        case(f'faults: {name} never erases: never accepted', hold_erase(addr, 10**9))

    def install_fault(label, times, **what):
        def go():
            r = updater_rig(old=old, new=fw, flash_err_ok=True)
            inject(r, times=times, **what)
            r.upload(f)
            r.ask(T_INSTALL, f[24:28]).ack(len(fw))
            r.idle(4000)
            assert r.hits, 'fault not reached'
            how = 'new firmware started' if r.starts else 'waiting'
            if times < 5:
                assert r.starts, f'a fault that happens {times} time(s) left the dryer waiting after 4 s'
                assert r.starts[0]['main'] == region(fw)
            elif not r.starts:
                h = r.hello(tries=3); assert h['why'] == 4, h
                r.ask(T_LEAVE).nak(1)
            how += f'; {len(r.d.resets) - 2} extra resets, {len(r.hits)} failed operations'
            if times >= 5:
                # power cycles with the fault still there: never a mixture
                for _ in range(3):
                    r.power_cycle(); r.idle(3000)
                assert not r.starts, 'started although the install cannot succeed'
            r.check()
            return how
        case(f'faults: {label}', go)
    for times in (1, 10**9):
        tag = 'once' if times == 1 else 'always'
        install_fault(f'main word fails {tag} during install', times, programs={MAIN + 0x804})
        install_fault(f'main page fails to erase {tag} during install', times, erases={MAIN + 0x800})

    def rec_fault(label, times, entry_index, page_extra=(), erases=()):
        """Record slot `entry_index` (0 = first write: "pending") does not program."""
        def go():
            r = updater_rig(old=old, new=fw, flash_err_ok=True, extra=dict(page_extra))
            st = state(r.d.flash_image())
            progs = {REC[0] + 16 * entry_index + 8} if entry_index is not None else set()
            inject(r, programs=progs, erases=set(erases), times=times)
            r.upload(f)
            a = r.ask(T_INSTALL, f[24:28])
            seen = f'INSTALL answered {a!r}'
            n = len(r.starts)
            if a.type == T_NAK:
                a.nak(7); assert not r.mainops()
                r.leave(old, 500)
            else:
                a.ack(len(fw))
                r.idle(4000)
                if not r.starts:
                    r.power_cycle(); r.idle(6000)
                    assert r.starts, f'dryer stuck ({seen}; record {state(r.d.flash_image())})'
                got = r.starts[-1]['main']
                seen += '; started ' + ('new' if got == region(fw) else 'old')
                st = state(r.d.flash_image()); seen += f'; record kind {st and st["kind"]}'
            for _ in range(4 if FULL else 1):
                r.power_cycle(); r.idle(1500)
                if not r.starts[n:]: r.idle(62000, lambda: bool(r.starts[n:]))
                assert r.starts[n:], f'no start after a power cycle ({seen})'
                n = len(r.starts)
            r.check()
            return seen + f'; {len(r.hits)} failed operations'
        case(f'faults: {label}', go)
    c = crc(old)
    for idx, name in ((0, 'pending'), (1, 'second entry'), (2, 'third entry'), (3, 'fourth entry'))[:4 if FULL else 2]:
        rec_fault(f'record slot of the {name} does not program', 10**9, idx)
    if FULL: rec_fault('record slot fails once', 1, 0)
    full = rec_pages([entry(i + 1, PASSED, 0, c) for i in range(128)], [entry(i + 129, PASSED, 0, c) for i in range(128)])
    rec_fault('record page will not erase at a switch (always)', 10**9, None, full, erases={REC[0]})
    def uncounted():
        """On trial, and the next start can't be recorded: offer the rescue instead of never counting up."""
        page = rec_pages([entry(i + 1, PASSED, 0, c) for i in range(123)] + [entry(124, START, 1, crc(fw))])
        r = rig(old=fw, extra=page, flash_err_ok=True); inject(r, erases={REC[1]}, times=10**9)
        r.power_cycle(); n = len(r.starts); r.idle(3000); assert len(r.starts) == n, 'started uncounted'
        h = r.hello(); assert h['why'] == 3, h
        r.power_cycle(); n = len(r.starts); r.idle(62500, lambda: len(r.starts) > n); assert len(r.starts) > n, 'never started'
        assert r.hits; r.check()
    case('faults: a trial start that cannot be recorded waits for the ESP32 first', uncounted)
    if FULL: rec_fault('record page fails to erase once at a switch', 1, None, full, erases={REC[0]})

# ================= extra attacks =================
def t_extra():
    fw = NEW(length=0x344); f = file_for(fw, PAGE0)
    def noise_timeout(label, blob, every_us, reason3):
        def go():
            c = crc(OLD())
            r = updater_rig(extra=rec_pages([entry(1, START, 3, c)])) if reason3 == 'req' else \
                rig(extra=rec_pages([entry(1, START, 3, c)])) if reason3 else updater_rig()
            limit = 60000 if reason3 is True else 30000
            t = r.d.ms
            # a false frame of up to 270 bytes, fed slowly, may put the check off (the spec is silent)
            slack = 14000 if blob[:2] == b'\xa5\x5a' else 200
            n = int((limit + slack + 2000) * 1000 / every_us)
            r.d.serial.send((blob * (1 + n // len(blob)))[:n], gap_us=every_us - 87)
            set_speed(1500)
            try: r.d.run_until(lambda: bool(r.starts), limit + slack + 1000)
            finally: set_speed(Q_NORMAL)
            assert r.starts, f'still waiting {r.d.ms - t} ms later while junk keeps arriving (limit {limit} ms)'
            took = r.starts[0]['ms'] - t
            assert limit - 100 <= took <= limit + slack, took
            r.check()
            return f'started after {took} ms'
        case(f'extra: {label}: still times out', go)
    if FULL: noise_timeout('a byte of text every 20 ms', b'[I][wifi:000]: retrying\r\n', 20000, False)
    noise_timeout('A5 5A junk, a byte every 20 ms', b'\xa5\x5a\x01\x01\x00\x01zz', 20000, False)
    if FULL:
        noise_timeout('reason 3 wait with text arriving', b'boot text\r\n', 20000, True)
    def busy_flood():
        r = updater_rig(new=fw)
        for n in (1, 2, 3, 20, 300):
            # bytes that arrive while the updater is working out HELLO's answer
            r.d.serial.send(frame(T_HELLO, 1) + b'\xa5\x5a' * n); r.run(150); r.frames(); r.rx.clear()
            r.hello(tries=2)
        r.d.serial.send(frame(T_HELLO, 1) * 6); r.run(400); got = r.frames(); r.rx.clear()
        r.hello(tries=2); r.upload(f)
        r.d.serial.send(frame(T_FINISH, 3) + bytes(2000)); r.run(400); r.frames(); r.rx.clear()
        r.hello(tries=2); r.install(f); r.check()
        return f'{len(r.d.serial.lost)} bytes overran and the receiver carried on; {len(got)} of 6 back-to-back HELLOs answered'
    case('extra: bytes arriving while the updater is busy do not wedge the receiver', busy_flood)
    def stale():
        a = fw; b = NEW(length=0x300); fa = f; fb = file_for(b, PAGE0, version=b'b')
        r = updater_rig(new=a, more=[b])
        r.upload(fa); r.begin(fb).ack(0)
        r.ask(T_INSTALL, fa[24:28]).nak(); r.ask(T_INSTALL, fb[24:28]).nak()
        r.data(0, b[:256]).ack(256); r.ask(T_INSTALL, fa[24:28]).nak()
        r.upload(fa); r.begin(fa).ack(0); r.ask(T_INSTALL, fa[24:28]).nak()
        assert not r.recops() and not r.mainops()
        # a refused BEGIN after a finished upload
        r.upload(fa); r.begin(file_for(b, PAGE0, board=bytes(12))).nak(3)
        x = r.ask(T_INSTALL, fa[24:28])
        r.check()
        return f'INSTALL after a later BEGIN is refused; after a *refused* BEGIN, INSTALL of the earlier file answers {x!r}'
    case('extra: INSTALL cannot use an upload that a later BEGIN replaced', stale)
    def reason_over_trial():
        c = crc(OLD())
        for how in ('set', 'req'):
            for end in (('timeout', 'leave') if FULL or how == 'req' else ('leave',)):
                r = rig(extra=rec_pages([entry(1, START, 3, c)]))
                if how == 'set': r.d.keys.held = {'set'}; r.run(1200); r.d.keys.held = set()
                else: r.to_updater()
                assert r.hello()['why'] == (2 if how == 'set' else 1)
                t = r.d.ms
                if end == 'leave': s = r.leave(OLD(), 500)
                else:
                    s = r.wait_start(31000); assert s and 29900 <= s['ms'] - t <= 30200, (s and s['ms'] - t)
                assert s['wdg']
                # the "skip the wait" note is used once: the next restart waits again
                n = len(r.starts); r.d._restart('software'); r.run(1500)
                assert len(r.starts) == n and r.hello()['why'] == 3, 'the note was not cleared'
                r.check()
    case('extra: SET or request beats the failed trial; LEAVE/timeout skip the 60 s once', reason_over_trial)
    def counts():
        c = crc(OLD())
        for n in (3, 4, 200, 255):
            r = rig(extra=rec_pages([entry(1, START, n, c)])); r.run(1500)
            assert not r.starts and r.hello()['why'] == 3, n
            r.leave(OLD()); r.check()
        r = rig(extra=rec_pages([entry(1, START, 3, c)]))
        for k in range(3 if FULL else 1):
            assert r.wait_start(61000), k
            r.power_cycle()
        assert not r.recops(), r.recops()[:3]
        r.check()
    case('extra: start counts of 3 and more wait; a failed trial adds no entries', counts)
    def halves():
        c = crc(OLD())
        full = b''.join(entry(i + 129, PASSED, 0, c) for i in range(128))
        old = b''.join(entry(i + 1, PASSED, 0, c) for i in range(128))
        blank = b'\xff' * 1024
        for name, other in (('first half erased', blank + old[1024:]), ('second half erased', old[:1024] + blank),
                            ('only slot 0 blank', b'\xff' * 16 + old[16:]), ('only the last slot non-blank', b'\xff' * 2032 + old[-16:])):
            for page in (0, 1):
                e = {REC[page]: full, REC[1 - page]: other}
                r = rig(extra=e); expect_started(r, OLD()); x = do_update(r, 3, 'pass'); pass_trial(r)
                r.power_cycle(); expect_started(r, x, 2000, since=len(r.starts)); r.check()
        rnd = random.Random(9)
        for trial in range(12 if FULL else 3):
            # damaged slots scattered among blank ones after the newest entry
            slots = [entry(1, PASSED, 0, c)] + [None if rnd.random() < 0.6 else bytes(rnd.randrange(256) for _ in range(16))
                                                for _ in range(127 if trial % 2 else rnd.randrange(3, 40))]
            r = rig(extra=rec_pages(slots)); expect_started(r, OLD()); x = do_update(r, 4, 'pass')
            r.power_cycle(); expect_started(r, x, 2000, since=len(r.starts)); pass_trial(r); r.check()
    case('extra: half-erased and speckled record pages', halves)
    def unstable():
        # an entry that read as good and later does not: the first "pending" goes bad mid-install
        fwn = NEW(length=0xA10); g = file_for(fwn, PAGE0)
        e = rec_pages([entry(1, PENDING, 0, crc(fwn))]); e.update(holding(fwn))
        for n in (0, 1, 5, 30, 200):
            r = rig(extra=e, new=fwn)
            r.d.cut_power(4 + n)
            try: r.run(3000); raise AssertionError(f'no cut at {n}')
            except PowerCut: pass
            r.d.flash_load(REC[0] + 12, b'\0\0\0\0')
            r.d.power_up(); s = expect_started(r, fwn, 3000, since=len(r.starts)); r.check()
    case('extra: the first "pending" entry turning bad during the install does not matter', unstable)
    def bigold():
        big = standin(6, 'run', MAXLEN)
        small = standin(2, 'run', 0x10C)
        r = updater_rig(old=big, new=small); g = file_for(small, PAGE0)
        r.upload(g); r.install(g)
        assert r.main() == region(small), 'old firmware left behind'
        r.check()
    case('extra: a small firmware over a 46 KB one leaves the rest blank', bigold)
    def passedcut():
        n = 0
        for op in range(4):
            for during, seed in [(False, 0), (True, 1), (True, 2)] + ([(True, 3), (True, 4)] if FULL else []):
                r, fw = fresh_trial('pass'); expect_started(r, fw, 1000, since=0); r.run(3)
                r.d.cut_power(op, during=during, seed=seed)
                r.d.mu.mem_write(FLAG_AT, struct.pack('<I', F_PASS))
                try: r.run(100); raise AssertionError('no cut')
                except PowerCut: pass
                r.d.power_up(); s = expect_started(r, fw, 2000, since=len(r.starts))
                st = state(r.d.flash_image()); assert st['kind'] == START and st['count'] == 2, st
                pass_trial(r); r.power_cycle(); s = expect_started(r, fw, 500, since=len(r.starts))
                assert s['state']['kind'] == PASSED and not s['wdg']; r.check(); n += 1
        CUTS[0] += n
        return f'{n} cuts'
    case('extra: power cut while the main firmware writes "Passed"', passedcut)
    def stuckrecord():
        c = crc(OLD())
        full = rec_pages([entry(i + 129, START if i == 127 else PASSED, 1 if i == 127 else 0, c) for i in range(128)],
                         [entry(i + 1, PASSED, 0, c) for i in range(128)])
        r = rig(extra=full, flash_err_ok=True); inject(r, erases={REC[1]})
        r.idle(3000)
        first = len(r.starts)
        if not first: r.idle(62000, lambda: bool(r.starts))
        assert r.starts, 'on trial with a record page that cannot be erased: the dryer never starts'
        r.bad = [b for b in r.bad if b[0] != 'under-4-blank-entries-on-trial']
        r.check()
        return f'started at {r.starts[0]["ms"]} ms, record count {r.starts[0]["state"]["count"]}, {len(r.hits)} failed erases'
    case('extra: record page stuck while on trial (observed)', stuckrecord)

# ================= the checks can fail =================
def t_selfcheck():
    def must_fail(r, what, kind):
        try: r.check()
        except AssertionError as e:
            assert kind in str(e), f'{what}: failed for another reason: {e}'
            return
        raise AssertionError(f'{what}: the helper did not notice')
    def corrupted():
        fw = NEW(); f = file_for(fw, PAGE0)
        r = updater_rig(new=fw); r.upload(f); r.install(f)
        assert r.main() == region(fw)
        r.d.flash_load(MAIN + 0x20, bytes([fw[0x20] ^ 1]))
        assert r.main() != region(fw), 'a corrupted installed byte compares equal'
        r.power_cycle(); r.run(200)
        must_fail(r, 'corrupted installed byte', 'MIXTURE')
    case('selfcheck: one corrupted installed byte is caught at the next start', corrupted)
    for how, kind, what in (('page0', 'violations', 'a stand-in writing the first page'),
                            ('heater', 'heater-on', 'a stand-in driving PA9 high'),
                            ('nonblank', 'flash_errors', 'a stand-in programming a non-blank word')):
        def go():
            fw = standin(3, how)
            r = Rig(chip(fw), allowed=[fw]); r.run(30)
            must_fail(r, what, kind)
        case(f'selfcheck: {what} is caught', go)
    def mixture_install():
        fw = NEW(length=0xA10); e = rec_pages([entry(1, PENDING, 0, crc(fw))]); e.update(holding(fw))
        r = rig(extra=e, new=fw)
        inner = r.d._flash_op
        def skip(kind, a, old, new):          # the test side loses one word during the install
            inner(kind, a, old, old if a == MAIN + 0x100 and kind == 'program' else new)
        r.d._flash_op = skip
        r.flash_err_ok = True; r.idle(3000)
        if not r.starts: return 'the updater refused to start the damaged copy'
        must_fail(r, 'lost word', 'MIXTURE')
        return 'caught by the helper'
    case('selfcheck: a word lost during an install cannot go unnoticed', mixture_install)

TESTS = {n[2:]: f for n, f in list(globals().items()) if n.startswith('t_')}
ORDER = ['selfcheck', 'startup', 'normal', 'real', 'files', 'holding', 'messages', 'extra', 'trial', 'record', 'faults', 'cuts']

if __name__ == '__main__':
    args = sys.argv[1:]
    if 'list' in args: print(' '.join(ORDER)); sys.exit(0)
    if 'full' in args: FULL = True; args.remove('full')
    T = time.time()
    for name in (args or ORDER):
        t = time.time()
        print(f'--- {name}', flush=True)
        try: TESTS[name]()
        except Exception:
            traceback.print_exc(); RESULTS.append((name, False))
        print(f'--- {name} took {time.time() - t:.0f}s', flush=True)
    failed = [n for n, ok in RESULTS if not ok]
    print(f'\n{len(RESULTS) - len(failed)} passed, {len(failed)} failed, {CUTS[0]} power cuts, '
          f'{time.time() - T:.0f}s ({"full" if FULL else "quick"})')
    for n in failed: print('  FAILED:', n)
    if not failed and RESULTS: print('ALL PASSED')
    sys.exit(1 if failed or not RESULTS else 0)
