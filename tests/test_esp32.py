# X4L: Dry Harder - MIT license (see LICENSE)
"""python test_esp32.py [names]      the ESP32 half of wireless updates (../esp32/components/dryer_update)
python test_esp32.py list

The protocol core is compiled for the Mac and talks, byte by byte, to the real updater.bin and the
real main firmware in the emulator.  The /dryer routes are compiled with ESPHome's own login and
origin code.  Emulator only: nothing here touches a serial port or the network.

Needs DRYER_BACKUP (your factory backup), clang++, and the ESPHome source (ESPHOME_SRC, default: the uv install).
"""
import ctypes as C, glob, os, random, shutil, struct, subprocess, sys, tempfile, time, traceback
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, '..')]
import build
import test_updater as tu                       # sets the emulator to 6000 instructions per ms
import emu_boot as eb, build_updater as bu, update_command as ac, dryer_control as uc, make_update as mu

COMP = os.path.join(HERE, '..', 'esp32', 'components', 'dryer_update')
FACTORY = os.environ['DRYER_BACKUP']
BOARD_ID = tu.BOARD
with open(os.path.join(HERE, '..', 'wireless', 'updater.bin'), 'rb') as f: UPDATER = f.read()
SRC = build.image('learned')
CMD = ac.add_command(SRC)
FULL = bu.add_updater(CMD, UPDATER)
crc = tu.crc
PAGE0_CRC = mu.crc(SRC[:2048])

def new_image(version=b'1.2'):
    """Another firmware: the same with another version number."""
    b = bytearray(CMD); i = b.index(b'Harder 1.1') + 7; b[i:i + 3] = version; return bytes(b)

def old_image():
    """The last firmware from before the rename, whose startup line begins "FauxPi V8.8(b)"."""
    keep = uc.NAME, uc.version_bytes, ac.tagged
    line = lambda text: lambda *_: (text + b'\r\n\0').ljust(len(uc.VER_ORIG), b'\0')
    try:
        uc.NAME = 'FauxPi'
        uc.version_bytes = line(b'FauxPi V8.8(b) Extra Crispy 100C +stat+ctl+hl41')
        ac.tagged = line(b'FauxPi V8.8(b) Extra Crispy 100C +ctl+hl41+wl1')
        return ac.add_command(uc.apply(build.image('status'), hl=True, learn=True))
    finally: uc.NAME, uc.version_bytes, ac.tagged = keep

def update_file(img=None, version=None, uid=BOARD_ID, **kw):
    return mu.make(img or new_image(), uid, UPDATER, PAGE0_CRC, version, **kw)

def raw_file(fw, board=BOARD_ID, page=None, **over):
    """A file for any firmware region, stand-ins included."""
    return tu.file_for(fw, page or FULL[:2048], board=board, **over)

def fw_region(img): return img[0x800:0xC000]

# ================= building the harness =================
BUILD = tempfile.mkdtemp(prefix='esp32_harness_')
_libs = {}
def compile_lib(name, sources, flags=()):
    out = os.path.join(BUILD, name + '.dylib')
    subprocess.run(['clang++', '-std=c++20' if '-DWEB' in flags else '-std=c++17', '-O1', '-g', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror',
                    '-Wno-unused-parameter', '-Wno-deprecated-declarations', '-Wno-unused-function',
                    *flags, '-I', COMP, *sources, '-o', out], check=True)
    return C.CDLL(out)

TXFN = C.CFUNCTYPE(None, C.POINTER(C.c_uint8), C.c_size_t)

def core_lib():
    if 'core' not in _libs:
        L = compile_lib('core', [os.path.join(HERE, 'esp32_harness.cpp'), os.path.join(COMP, 'updater_core.cpp')])
        L.h_new.restype = C.c_void_p
        L.h_new.argtypes = [TXFN, TXFN]
        for n, a, r in (('free', [], None), ('start', [C.c_uint32], None), ('poll', [C.c_uint32], None),
                        ('rx', [C.c_char_p, C.c_size_t, C.c_uint32], None), ('heap', [C.c_size_t], None),
                        ('blocks', [], C.c_int), ('upload_begin', [C.c_size_t, C.c_uint32], C.c_char_p),
                        ('upload_data', [C.c_size_t, C.c_char_p, C.c_size_t, C.c_uint32], None),
                        ('upload_end', [C.c_uint32], C.c_char_p), ('install', [C.c_uint32, C.c_uint32], C.c_char_p),
                        ('cancel', [C.c_uint32], C.c_char_p), ('phase', [], C.c_char_p),
                        ('phase_text', [], C.c_char_p), ('message', [], C.c_char_p), ('dryer', [], C.c_char_p),
                        ('ask', [], None), ('result', [], C.c_int), ('waiting', [], C.c_int), ('progress', [], C.c_int),
                        ('paused', [], C.c_int)):
            f = getattr(L, 'h_' + n); f.argtypes = [C.c_void_p] + a; f.restype = r
        L.h_crc.argtypes = [C.c_char_p, C.c_size_t]; L.h_crc.restype = C.c_uint32
        _libs['core'] = L
    return _libs['core']

# ================= the simulated ESP32 =================
NAMES = {1: 'HELLO', 2: 'BEGIN', 3: 'DATA', 4: 'FINISH', 5: 'INSTALL', 6: 'LEAVE'}
NONE, OK, FAILED, UNSURE = 0, 1, 2, 3

class Faults:
    """Loses, corrupts and duplicates single bytes."""
    def __init__(self, seed, lose=0.0, corrupt=0.0, dup=0.0):
        self.r = random.Random(seed); self.p = (lose, corrupt, dup); self.count = [0, 0, 0]
    def __call__(self, data):
        out = bytearray(); lose, corrupt, dup = self.p
        for b in data:
            x = self.r.random()
            if x < lose: self.count[0] += 1
            elif x < lose + corrupt: out.append(b ^ (1 << self.r.randrange(8))); self.count[1] += 1
            elif x < lose + corrupt + dup: out += bytes((b, b)); self.count[2] += 1
            else: out.append(b)
        return bytes(out)

class Link:
    """A dryer (emulated) and an ESP32 (the compiled core) joined by two wires."""
    def __init__(self, image=None, board=True, faults_tx=None, faults_rx=None):
        image = FULL if image is None else image
        if board:
            self.b = eb.Board(image, chip_id=BOARD_ID, on_crash='hang'); self.d = self.b.d
        else:
            self.b = None; self.d = eb.Dryer(image, on_crash='hang', chip_id=BOARD_ID)
        self.L = core_lib(); self.ftx, self.frx = faults_tx, faults_rx
        self.d.serial._read = len(self.d.serial.tx_log)
        self.out = bytearray(); self.lines = []; self.sent = bytearray(); self.frames = []; self.texts = []
        self.approved = None; self.bad = []; self.history = []; self.watch = None
        self.wire_rx = True
        self.h = None
        self.esp_start()
    # ---- the ESP32 ----
    def esp_start(self):
        """Power up (or restart) the ESP32: everything it knew is gone."""
        if self.h: self.L.h_free(self.h)
        self._tx = TXFN(lambda p, n: self._on_tx(C.string_at(p, n)))
        self._line = TXFN(lambda p, n: self.lines.append(C.string_at(p, n)))
        self.h = self.L.h_new(self._tx, self._line)
        self.L.h_start(self.h, self.d.ms)
        self.approved = None; self.out.clear()
    def restart_esp(self):
        # a restarting ESP32 prints its boot text on the same wire
        self.d.serial.send(b'ESP-ROM:esp32c3-api1-20210207\r\nrst:0x3 (RTC_SW_SYS_RST),boot:0xd\r\n')
        self.esp_start()
    def _on_tx(self, data):
        self.sent += data; self.out += data
        if data[:2] == b'\xa5\x5a':
            t = data[2]; self.frames.append((self.d.ms, NAMES.get(t, t), data[6:-4]))
            if t == 5 and (self.approved is None or struct.unpack('<I', data[6:10])[0] != self.approved):
                self.bad.append(('INSTALL-without-a-press', self.d.ms))
        else:
            self.texts.append((self.d.ms, data))
    def upload(self, f, chunk=1460, total=None, stop_at=None):
        total = len(f) if total is None else total
        e = self.L.h_upload_begin(self.h, total, self.d.ms)
        self.history.append((self.d.ms, 'upload', e.decode()[:30] if e else 'taken', self.phase))
        # an upload that is taken (or drops the old file) ends the old press; one refused because an
        # update is running changes nothing
        if not (e and b'update is running' in e): self.approved = None
        if e: return e.decode()
        for i in range(0, len(f), chunk):
            if stop_at is not None and i >= stop_at: return None
            self.L.h_upload_data(self.h, i, f[i:i + chunk], len(f[i:i + chunk]), self.d.ms)
        e = self.L.h_upload_end(self.h, self.d.ms)
        return e.decode() if e else None
    def install(self, f=None, crc_=None):
        c = struct.unpack_from('<I', f, 24)[0] if crc_ is None else crc_
        e = self.L.h_install(self.h, c, self.d.ms)
        if not e: self.approved = c
        self.history.append((self.d.ms, 'press', f'{c:08x}', e.decode()[:30] if e else 'taken', self.phase))
        return e.decode() if e else None
    def cancel(self):
        e = self.L.h_cancel(self.h, self.d.ms)
        return e.decode() if e else None
    phase = property(lambda s: s.L.h_phase(s.h).decode())
    message = property(lambda s: s.L.h_message(s.h).decode())
    result = property(lambda s: s.L.h_result(s.h))
    waiting = property(lambda s: s.L.h_waiting(s.h))
    paused = property(lambda s: bool(s.L.h_paused(s.h)))
    dryer = property(lambda s: s.L.h_dryer(s.h).decode())
    progress = property(lambda s: s.L.h_progress(s.h))
    blocks = property(lambda s: s.L.h_blocks(s.h))
    def count(self, name): return sum(1 for f in self.frames if f[1] == name)
    def lu1(self): return sum(1 for t in self.texts if t[1].startswith(b'!LU1'))
    # ---- time ----
    def step(self):
        self.d.run_ms(1)
        data = self.d.serial.read()
        if data:
            if self.frx: data = self.frx(data)
            if data and self.wire_rx: self.L.h_rx(self.h, data, len(data), self.d.ms)
        self.L.h_poll(self.h, self.d.ms)
        if self.out:
            data = bytes(self.out); self.out.clear()
            if self.ftx: data = self.ftx(data)
            if data: self.d.serial.send(data)
        if self.watch: self.watch(self)
    def run(self, ms):
        end = self.d.ms + ms
        while self.d.ms < end: self.step()
    def until(self, pred, ms, what='condition'):
        end = self.d.ms + ms
        while self.d.ms < end:
            if pred(): return
            self.step()
        raise AssertionError(f'{what} not reached in {ms} ms: phase {self.phase}, "{self.message}", '
                             f'frames {[f[1] for f in self.frames][-6:]}')
    def phase_in(self, *names, ms=30000):
        self.until(lambda: self.phase in names, ms, f'phase {names}')
    def settle(self, ms=12000):
        """The dryer running and heard."""
        self.run(ms)
    # ---- what the dryer is doing ----
    def mark(self): self.n_tx = len(self.d.serial.tx)
    def status_since(self, mark): return b'FP L run=' in self.d.serial.tx[mark:]
    def firmware_runs(self, ms=60000):
        """Wait until the main firmware is sending status lines."""
        m = len(self.d.serial.tx)
        self.until(lambda: b'FP L run=' in self.d.serial.tx[m:], ms, 'firmware status lines')
    def record(self):
        return tu.state(self.d.flash_image())
    def check(self, heaters=True):
        self.d.check()
        assert not self.bad, (self.bad[:3], self.history[-8:])
        if heaters: assert not self.d.heaters.events('on'), self.d.heaters.events('on')[:3]
    def close(self):
        if self.h: self.L.h_free(self.h); self.h = None

def installed(k, img):
    f = k.d.flash_image()
    return f[0x800:0xC000] == fw_region(img)

def untouched(k, before):
    """Main firmware, first page, updater and saved pages as they were."""
    f = k.d.flash_image()
    for a, b in ((0, 0xC000), (0x18000, 0x1A000), (0x1E800, 0x20000)):
        assert f[a:b] == before[a:b], f'flash changed in {a:#x}-{b:#x}'

# ================= tests =================
def t_full():
    """Upload, press Install, installed, on trial, answered, passed; saved pages unchanged."""
    k = Link(); k.settle()
    assert b'FP L run=' in k.d.serial.tx and any(l.startswith(b'FP L ') for l in k.lines)
    assert [t for t in k.texts if t[1].startswith(b'!LU0')], 'no !LU0 after the start'
    before = k.d.flash_image()
    new = new_image(); f = update_file(new)
    assert k.upload(f) is None and k.blocks == 1
    k.run(20000)
    assert k.phase == 'idle' and not k.lu1() and not k.count('BEGIN') and not k.paused, 'an upload did something'
    nlines = len(k.lines); seen = []; t0 = k.d.ms
    k.watch = lambda k: seen.append((k.d.ms, k.phase, k.paused, k.progress))
    assert k.install(f) is None
    k.phase_in('trial', ms=60000)
    t_trial = k.d.ms
    k.until(lambda: not k.paused, 20000, 'commands resumed')
    t_resume = k.d.ms
    k.phase_in('done', ms=150000)
    k.watch = None
    assert k.result == OK and installed(k, new), k.message
    r = k.record(); assert r['kind'] == 4 and r['crc'] == struct.unpack_from('<I', f, 24)[0], r
    fl = k.d.flash_image()
    assert fl[0x1E800:] == before[0x1E800:] and fl[:0x800] == before[:0x800] and fl[0x18000:0x1A000] == before[0x18000:0x1A000]
    assert 'Harder 1.2' in k.dryer, k.dryer
    assert all(p for ms, ph, p, _ in seen if ph in ('settle', 'ask', 'hello', 'begin', 'data', 'finish', 'install', 'wait_new'))
    order = [ph for i, (_, ph, _, _) in enumerate(seen) if i == 0 or ph != seen[i - 1][1]]
    assert order == ['settle', 'ask', 'hello', 'begin', 'data', 'finish', 'install', 'wait_new', 'trial', 'done'], order
    prog = [g for _, ph, _, g in seen if ph == 'data']
    assert prog == sorted(prog) and prog[-1] >= 98, prog[-5:]
    assert k.count('INSTALL') == 1 and k.count('LEAVE') == 0 and k.blocks == 0
    lu1_at = next(ms for ms, d in k.texts if d.startswith(b'!LU1'))
    assert lu1_at - t0 >= 3400
    # nothing binary reached the line parser
    bad = [l for l in k.lines[nlines:] if b'\xa5\x5a' in l or any(c > 126 or (c < 32 and c not in (10, 13)) for c in l)]
    assert not bad, bad[:3]
    assert not any(l.startswith(b'FPR LU') for l in k.lines)
    k.check(); k.close()
    return f'transfer and install {(t_trial - t0) / 1000:.1f} s, commands back after {(t_resume - t0) / 1000:.1f} s'

def _faulty(seed, **rates):
    tx, rx = Faults(seed, **rates), Faults(seed + 1000, **rates)
    k = Link(faults_tx=tx, faults_rx=rx); k.settle()
    before = k.d.flash_image()
    new = new_image(); f = update_file(new)
    assert k.upload(f) is None and k.install(f) is None
    k.phase_in('trial', 'failed', 'done', ms=200000)
    assert k.phase == 'trial', k.message
    k.until(lambda: not k.paused, 40000, '!LU0 answer')
    assert installed(k, new)
    fl = k.d.flash_image(); assert fl[0x1E800:] == before[0x1E800:] and fl[:0x800] == before[:0x800]
    k.check(); k.close()
    resent = sum(1 for a, b in zip(k.frames, k.frames[1:]) if a[1:] == b[1:] and a[1] != 'HELLO')
    return f'{sum(tx.count) + sum(rx.count)} bytes spoilt, {resent} messages sent again'

def t_lost(): return _faulty(11, lose=0.0006)
def t_corrupt(): return _faulty(22, corrupt=0.0006)
def t_dup(): return _faulty(33, dup=0.0006)
def t_mixed():
    return '; '.join(_faulty(s, lose=0.0004, corrupt=0.0004, dup=0.0004) for s in (44, 55))

def t_refusals():
    """Bad files: refused before anything is sent to the dryer."""
    k = Link(); k.settle()
    good = update_file()
    def flip(i): b = bytearray(good); b[i] ^= 1; return bytes(b)
    def rehdr(off, data):
        b = bytearray(good); b[off:off + len(data)] = data; b[60:64] = struct.pack('<I', crc(b[:60])); return bytes(b)
    long_fw = bytes(47108)
    cases = {
        'damaged firmware': (flip(5000), 'damaged'), 'damaged header': (flip(20), 'damaged'),
        'wrong magic': (b'XXXX' + good[4:], "isn't a dryer update file"),
        'newer header': (rehdr(4, b'\2'), "isn't a dryer update file"),
        'cut off': (good[:30000], 'cut off'), 'very short': (good[:40], 'too short'),
        'extra bytes': (good + b'\0\0\0\0', 'extra bytes'),
        'too long (header says so)': (rehdr(20, struct.pack('<I', 47108))[:47168], 'too long'),
        'too big to upload': (raw_file(long_fw), 'too big'),
        'bad length': (rehdr(20, struct.pack('<I', len(good) - 65)), 'bad length'),
    }
    n = len(k.sent)
    for name, (f, word) in cases.items():
        e = k.upload(f)
        assert e and word in e, (name, e)
        assert k.blocks == 0 and k.install(crc_=0), name
    # a browser that sends part of the file and goes
    assert k.upload(good, stop_at=8000) is None and k.blocks == 1
    k.run(31000); assert k.blocks == 0, 'an abandoned upload is still held'
    # too little memory
    k.L.h_heap(k.h, 1000); e = k.upload(good); assert 'memory' in e and k.blocks == 0, e
    k.L.h_heap(k.h, 200000)
    assert not any(x in k.sent[n:] for x in (b'!LU1', b'\xa5\x5a')), 'something was sent to the dryer'
    # a checked file that nobody installs is dropped
    assert k.upload(good) is None; k.run(901000); assert k.blocks == 0 and k.install(good)
    k.check(); k.close()
    return f'{len(cases)} bad files'

def _refused_at_hello(f, word):
    """Before the ESP32 has ever met the updater it learns the board only after !LU1: it must then leave."""
    k = Link(); k.settle(); before = k.d.flash_image()
    assert k.upload(f) is None and k.install(f) is None
    k.phase_in('failed', ms=30000)
    assert word in k.message, k.message
    assert not k.count('BEGIN') and not k.count('DATA') and k.count('LEAVE') >= 1
    k.firmware_runs(15000); k.run(3000)
    assert not k.paused and k.blocks == 0
    untouched(k, before)
    # it remembers: the same file is now refused at upload, with nothing sent
    n = len(k.sent); e = k.upload(f); assert e and word in e, e
    assert b'!LU1' not in k.sent[n:] and b'\xa5\x5a' not in k.sent[n:]
    k.check(); k.close()

def t_wrongboard():
    _refused_at_hello(update_file(uid=bytes(range(1, 13))), 'different dryer')

def t_wrongpage():
    page = bytearray(FULL[:2048]); page[0x700] ^= 0xFF
    _refused_at_hello(raw_file(tu.fw_of(new_image()), page=bytes(page)), 'first page')

def t_busy():
    """A chamber running: a clear message and the dryer is left alone."""
    k = Link(); k.settle(); before = k.d.flash_image()
    k.d.serial.send(uc.frame('L', 'S', 1)); k.run(3000)
    assert b'FPR LS1 OK 1' in k.d.serial.tx
    f = update_file(); assert k.upload(f) is None and k.install(f) is None
    k.phase_in('failed', ms=15000)
    assert 'busy' in k.message and k.count('BEGIN') == 0 and k.count('HELLO') == 0 and not k.paused, k.message
    assert [c for _, c in k.d.resets] == ['power'] and k.d.heaters.events('on'), 'the chamber stopped'
    k.run(3000); assert b'FP L run=1' in k.d.serial.tx[-600:]
    untouched(k, before)
    k.d.serial.send(uc.frame('L', 'S', 0)); k.run(2000)
    k.check(heaters=False); k.close()

def t_noupdater():
    """No updater, and old firmware with no update command."""
    for img, word in ((CMD, 'no updater'), (SRC, 'no update command')):
        k = Link(img); k.settle()
        f = update_file(); assert k.upload(f) is None and k.install(f) is None
        k.phase_in('failed', ms=15000)
        assert word in k.message and not k.count('BEGIN') and not k.paused, k.message
        k.run(3000); assert [c for _, c in k.d.resets] == ['power']
        k.check(); k.close()

# ---- the ESP32 restarting ----
def _at(k, point):
    """Run an install up to the given point."""
    if point == 'settle': k.run(1000)
    elif point == 'ask': k.until(lambda: k.lu1(), 8000)
    elif point == 'hello': k.until(lambda: k.count('HELLO'), 10000)
    elif point == 'begin': k.until(lambda: k.count('BEGIN'), 10000)
    elif point == 'data': k.until(lambda: k.count('DATA') > 40, 20000)
    elif point == 'finish': k.until(lambda: k.count('FINISH'), 30000)
    elif point == 'install': k.until(lambda: k.count('INSTALL'), 30000)
    elif point == 'wait_new': k.phase_in('wait_new', ms=30000); k.run(500)
    elif point == 'trial': k.phase_in('trial', ms=40000); k.run(2000)

def _esp_restart(point):
    k = Link(); k.settle(); before = k.d.flash_image()
    new = new_image(); f = update_file(new)
    assert k.upload(f) is None and k.install(f) is None
    _at(k, point)
    k.restart_esp(); n_inst, n_begin, t0 = k.count('INSTALL'), k.count('BEGIN'), k.d.ms
    after = point in ('install', 'wait_new', 'trial')
    k.firmware_runs(60000); t = k.d.ms - t0
    k.run(100000)
    assert k.count('INSTALL') == n_inst and k.count('BEGIN') == n_begin, 'the restarted ESP32 carried on'
    assert k.phase == 'idle' and not k.paused and k.blocks == 0, (k.phase, k.message)
    if after:
        assert installed(k, new), point
        assert k.record()['kind'] == 4, ('new firmware did not pass', point, k.record())
    else:
        untouched(k, before)
        assert t < 40000, (point, t)
    k.check(); k.close()
    return f'{point}: firmware back after {t / 1000:.0f} s'

def t_esp_early(): return '; '.join(_esp_restart(p) for p in ('settle', 'ask', 'hello', 'begin'))
def t_esp_sending(): return '; '.join(_esp_restart(p) for p in ('data', 'finish'))
def t_esp_late(): return '; '.join(_esp_restart(p) for p in ('install', 'wait_new', 'trial'))

# ---- the dryer losing power ----
def t_power_sending():
    notes = []
    for point in ('hello', 'data', 'finish'):
        for off_ms in (2000, 30000):
            k = Link(); k.settle(); before = k.d.flash_image()
            f = update_file(); assert k.upload(f) is None and k.install(f) is None
            _at(k, point)
            k.d.power_off(); k.run(off_ms); k.d.power_up()
            k.until(lambda: k.phase in ('failed', 'found'), 40000)
            k.firmware_runs(60000); k.run(12000)
            assert k.phase in ('failed', 'idle') and k.result == FAILED, (point, off_ms, k.phase, k.message)
            assert not k.paused and k.blocks == 0 and not k.count('INSTALL')
            untouched(k, before); k.check(); k.close()
            notes.append(f'{point}/{off_ms // 1000}s')
    # off and staying off: give up, and only probe now and then
    k = Link(); k.settle(); f = update_file(); assert k.upload(f) is None and k.install(f) is None
    _at(k, 'data'); k.d.power_off(); k.phase_in('failed', ms=30000)
    assert 'stopped answering' in k.message, k.message
    n = len(k.frames); k.run(300000)
    hellos = [ms for ms, name, _ in k.frames[n:] if name == 'HELLO']
    assert len(hellos) <= 3 * (300000 // 45000 + 1) and k.count('LEAVE') <= 9, (len(hellos), k.count('LEAVE'))
    k.check(); k.close()
    return ', '.join(notes) + '; and staying off'

def t_power_installing():
    """Power cut at several points of the install: the new firmware ends up in place, or (cut before the
    updater had noted the install) the old one stays; either way the ESP32 doesn't claim more than it saw."""
    notes = []
    for after, during in ((3, False), (15, True), (40, False), (3000, False), (9000, True)):
        k = Link(); k.settle()
        new = new_image(); f = update_file(new); assert k.upload(f) is None and k.install(f) is None
        k.until(lambda: k.count('INSTALL'), 40000)
        k.d.cut_power(after=after, during=during, seed=after)
        k.until(lambda: not k.d.powered, 20000, 'the power cut')
        k.run(4000); k.d.power_up()
        k.phase_in('done', 'failed', ms=200000)
        if installed(k, new):
            assert k.result == OK and k.record()['kind'] == 4, (after, k.message, k.record())
            got = 'new'
        else:
            assert installed(k, CMD), ('neither firmware', after)
            assert k.result == FAILED, ('claimed success with the old firmware', after, k.message)
            got = 'old'
        said = ['', 'ok', 'failed', 'unsure'][k.result]
        k.check(); k.close()
        notes.append(f'after {after} flash writes: {got} firmware, ESP32 says {said}')
    return '; '.join(notes)

# ---- cancel ----
def t_cancel():
    notes = []
    for point in ('settle', 'ask', 'hello', 'begin', 'data', 'finish'):
        k = Link(); k.settle(); before = k.d.flash_image()
        f = update_file(); assert k.upload(f) is None and k.install(f) is None
        _at(k, point); n = k.count('LEAVE'); t0 = k.d.ms
        assert k.cancel() is None
        k.firmware_runs(20000); k.run(4000)
        assert k.phase == 'failed' and not k.paused and k.blocks == 0 and not k.count('INSTALL'), (point, k.phase, k.message)
        assert point == 'settle' or k.count('LEAVE') > n, (point, 'no LEAVE')
        untouched(k, before); k.check(); k.close()
    k = Link(); k.settle(); new = new_image(); f = update_file(new)
    assert k.upload(f) is None and k.install(f) is None
    for point in ('install', 'wait_new', 'trial'):
        _at(k, point)
        assert 'Too late' in (k.cancel() or ''), point
    k.phase_in('done', ms=150000); assert installed(k, new)
    k.check(); k.close()

# ---- new firmware that never answers ----
def t_never_answers():
    """A stand-in that dies as it starts: 3 trial starts, reason 3 shown, another file can be sent."""
    k = Link(); k.settle()
    bad = tu.standin(7, 'nofeed', 0x400); f = raw_file(bad)
    assert k.upload(f) is None and k.install(f) is None
    k.phase_in('found', ms=200000)
    assert k.waiting == 3 and k.result == FAILED and "didn't run properly" in k.message, (k.waiting, k.message)
    good = new_image(); g = update_file(good)
    assert k.upload(g) is None
    n = k.count('INSTALL'); k.run(30000)
    assert k.phase == 'found' and k.count('INSTALL') == n, 'sent without a press'
    assert k.install(g) is None
    k.phase_in('done', 'failed', ms=200000)
    assert k.result == OK and installed(k, good), k.message
    assert k.record()['kind'] == 4
    assert len(k.d.crashes) == 3, k.d.crashes      # the stand-in's three tries, and nothing else
    k.d.crashes.clear()
    k.check(); k.close()

def t_mute():
    """New firmware that runs but is never heard, and one that talks but never answers."""
    k = Link(); k.settle(); good = new_image(); f = update_file(good)
    assert k.upload(f) is None and k.install(f) is None
    k.phase_in('wait_new', ms=60000)
    k.wire_rx = False                  # as firmware that says nothing
    k.phase_in('failed', ms=400000)
    assert 'Nothing has been heard' in k.message and not k.paused, k.message
    assert k.record()['kind'] != 4, 'passed without ever being answered'
    # the user follows the advice: unplug and plug in, up to 3 times
    for i in range(3):
        k.d.power_off(); k.run(2000); k.d.power_up(); k.run(9000)
    k.wire_rx = True
    k.phase_in('found', ms=120000); assert k.waiting == 3, k.waiting
    g = update_file(new_image(b'1.3')); assert k.upload(g) is None and k.install(g) is None
    k.phase_in('done', ms=200000); assert installed(k, new_image(b'1.3'))
    k.check(); k.close()
    # talks, never answers: the real firmware with its answers to us lost
    k = Link(); k.settle(); good = new_image(); f = update_file(good)
    assert k.upload(f) is None and k.install(f) is None
    k.phase_in('wait_new', ms=60000)
    k.watch = None
    k.ftx = lambda d: b'' if d.startswith(b'!LU0') else d
    k.phase_in('failed', ms=100000)
    assert "doesn't answer" in k.message and not k.paused, k.message
    k.check(); k.close()

# ---- found waiting, and never HELLO for ever ----
def _waiting_dryer(reason, **kw):
    """A dryer whose updater waits for this reason."""
    if reason == 2:
        k = Link(**kw); k.settle(); k.d.power_off(); k.d.keys.held = {'set'}; k.run(100); k.d.power_up()
        k.run(1500); k.d.keys.held = set()
    elif reason == 3:
        k = Link(**kw); k.settle(); k.d.power_off()
        fw = crc(tu.fw_of(CMD))
        for i, e in enumerate((tu.entry(1, tu.TRIAL, 0, fw), tu.entry(2, tu.START, 3, fw))):
            k.d.flash_load(tu.REC[0] + 16 * i, e)
        k.run(100); k.d.power_up()
    elif reason == 4:
        img = bytearray(FULL); img[0x800:0xC000] = b'\xff' * 0xB800
        junk = tu.entry(1, tu.PENDING, 0, 0x1234)
        img[tu.REC[0] - tu.FLASH:tu.REC[0] - tu.FLASH + 16] = junk
        k = Link(bytes(img), **kw)
    return k

def t_found():
    """With no file, the firmware starts again in every case except reason 4."""
    notes = []
    for reason, limit in ((2, 230000), (3, 260000)):
        k = _waiting_dryer(reason)
        t0 = k.d.ms
        k.phase_in('found', ms=70000); assert k.waiting == reason and k.paused
        k.firmware_runs(limit); t = k.d.ms - t0
        k.run(10000)
        assert k.phase == 'idle' and not k.paused and k.count('LEAVE') >= 1, (reason, k.phase)
        n = k.count('HELLO'); k.run(120000); assert k.count('HELLO') == n, 'still sending HELLO'
        assert not k.count('BEGIN') and not k.count('INSTALL'); k.check(); k.close()
        notes.append(f'reason {reason}: firmware after {t / 1000:.0f} s')
    # reason 4: waits for ever by itself; we ask once and then leave it
    k = _waiting_dryer(4)
    k.phase_in('found', ms=20000); assert k.waiting == 4
    n = k.count('HELLO'); k.run(300000)
    assert k.count('HELLO') == n and not k.count('LEAVE') and k.phase == 'found'
    good = new_image(); f = update_file(good); assert k.upload(f) is None
    k.run(20000); assert not k.count('BEGIN')
    assert k.install(f) is None
    k.phase_in('done', ms=200000); assert k.result == OK and installed(k, good), k.message
    k.check(); k.close()
    notes.append(f'reason 4: {n} HELLO, then quiet; a file sent and installed')
    return '; '.join(notes)

def t_hold_cap():
    """Uploading again and again does not hold the dryer past ten minutes."""
    k = _waiting_dryer(2); k.phase_in('found', ms=70000)
    t0 = k.d.ms; f = update_file(); m = len(k.d.serial.tx)
    while b'FP L run=' not in k.d.serial.tx[m:]:
        assert k.d.ms - t0 < 660000, 'held longer than the cap'
        if k.phase == 'found': assert k.upload(f) is None
        k.run(60000)
    t = k.d.ms - t0
    assert not k.count('BEGIN') and not k.count('INSTALL'); k.check(); k.close()
    return f'firmware back within {t // 1000} s'

def t_found_cancel():
    k = _waiting_dryer(2); k.phase_in('found', ms=70000)
    assert k.cancel() is None
    k.firmware_runs(10000); k.run(3000)
    assert k.phase == 'idle' and 'current firmware' in k.message, (k.phase, k.message)
    k.check(); k.close()

def t_deaf():
    """The ESP32 can't hear the dryer at all: the updater must still get away."""
    for reason in (2, 3):
        k = _waiting_dryer(reason); k.wire_rx = False
        t0 = k.d.ms; m = len(k.d.serial.tx)
        k.until(lambda: b'FP L run=' in k.d.serial.tx[m:], 150000, f'firmware start (reason {reason})')
        k.check(); k.close()

def t_quiet():
    """A dryer that is off: HELLO now and then, never faster than every 45 s."""
    k = Link(); k.settle(); k.d.power_off(); n = len(k.frames); k.run(600000)
    at = [ms for ms, name, _ in k.frames[n:]]
    starts = [a for i, a in enumerate(at) if i == 0 or a - at[i - 1] > 5000]
    assert min(b - a for a, b in zip(starts, starts[1:])) >= 45000 and len(at) <= 3 * len(starts)
    assert {name for _, name, _ in k.frames[n:]} == {'HELLO'}
    k.close()

# ---- which firmware is it? ----
def t_version():
    want = b'X4L Dry Harder 1.1'
    asked = lambda k: sum(1 for t in k.texts if t[1].startswith(b'!LV'))
    said = lambda k: sum(1 for l in k.lines if want in l)
    # the startup line was heard: no question needed
    k = Link(); k.settle(); assert k.L.h_dryer(k.h) == want and asked(k) == 0, (k.L.h_dryer(k.h), asked(k))
    # only the ESP32 restarts: it asks once by itself, and the dryer is not restarted
    lu0 = lambda: sum(1 for t in k.texts if t[1].startswith(b'!LU0'))
    k.restart_esp(); n = said(k); k.run(12000)
    assert k.L.h_dryer(k.h) == want and asked(k) == 1 and said(k) == n + 1, (k.L.h_dryer(k.h), asked(k), said(k) - n)
    # the button, any number of times; the answer is never taken for a start
    q = lu0()
    for i in range(3): k.L.h_ask(k.h); k.run(3000); assert asked(k) == 2 + i and said(k) == n + 2 + i
    assert lu0() == q, 'the answer was taken for a start'
    assert len(k.d.resets) == 1 and not [l for l in k.lines if b'LV0' in l]
    # pressed during an update: nothing is sent until it is over, and the update passes
    assert k.upload(update_file()) is None and k.install(update_file()) is None
    _at(k, 'data'); a = asked(k); k.L.h_ask(k.h); k.phase_in('trial', ms=60000); k.L.h_ask(k.h); k.run(5000)
    assert asked(k) == a, 'asked during an update'
    k.phase_in('done', ms=120000); k.run(5000); assert k.L.h_result(k.h) == OK and b'Harder 1.2' in k.L.h_dryer(k.h)
    k.check(); k.close()
    # firmware from before this command: the update command with its !LV0 text spoiled, so it only knows !LU
    assert CMD.count(b'!LV0*2A') == 1
    k = Link(bu.add_updater(CMD.replace(b'!LV0*2A', b'!LV0*--'), UPDATER))
    k.settle(); k.restart_esp(); k.run(15000)
    assert asked(k) == 1 and k.L.h_dryer(k.h) == b'', (asked(k), k.L.h_dryer(k.h)); assert len(k.d.resets) == 1
    k.check(); k.close()

def t_rename():
    """A dryer with firmware from before the rename: recognized, asked, updated, and recognized again."""
    old = b'FauxPi V8.8(b) Extra Crispy 100C +ctl+hl41+wl1'
    k = Link(bu.add_updater(old_image(), UPDATER)); k.settle(); assert k.L.h_dryer(k.h) == old, k.L.h_dryer(k.h)
    k.restart_esp(); k.run(12000); assert k.L.h_dryer(k.h) == old, k.L.h_dryer(k.h)      # by its answer to !LV0
    f = update_file(CMD); assert k.upload(f) is None and k.install(f) is None
    k.phase_in('done', ms=300000); k.run(5000)
    assert k.L.h_result(k.h) == OK and k.L.h_dryer(k.h) == b'X4L Dry Harder 1.1', k.L.h_dryer(k.h)
    # and back again
    f = update_file(old_image(), version='old'); assert k.upload(f) is None and k.install(f) is None
    k.phase_in('done', ms=300000); k.run(5000); assert k.L.h_result(k.h) == OK and k.L.h_dryer(k.h) == old
    k.check(); k.close()

# ---- INSTALL only for a press ----
def t_press():
    k = Link(); k.settle()
    a, b = update_file(new_image(b'1.2')), update_file(new_image(b'1.3'))
    assert k.upload(a) is None; k.run(30000)
    assert not k.count('INSTALL') and not k.lu1(), 'an upload alone did something'
    assert k.install(b), 'a press for another file was taken'
    assert k.install(crc_=0x12345678)
    assert k.install(a) is None; _at(k, 'data'); assert k.upload(b), 'a new upload during an update was taken'
    assert k.cancel() is None; k.firmware_runs(20000); k.run(3000)
    assert k.upload(b) is None; assert k.install(a), 'the old press still counts'
    k.run(30000); assert not k.count('INSTALL')
    # the updater holds a finished file: stop the ESP32 between FINISH and INSTALL
    assert k.install(b) is None
    k.ftx = lambda d: b'' if d[:3] == b'\xa5\x5a\x05' else d
    k.until(lambda: k.count('INSTALL'), 40000); k.restart_esp(); k.ftx = None
    before = k.count('INSTALL'); k.run(90000)
    assert k.count('INSTALL') == before and fw_region(k.d.flash_image()) == fw_region(CMD)
    k.check(); k.close()

def t_fuzz():
    """Random presses, uploads, cancels, restarts and power cuts: INSTALL only ever follows its press."""
    files = [update_file(new_image(t)) for t in (b'1.2', b'1.3')]
    installs = presses = 0
    for seed in (1, 2, 3):
        r = random.Random(seed); k = Link(); k.settle()
        for _ in range(45):
            x = r.randrange(10); f = r.choice(files)
            if x < 3: k.upload(f)
            elif x < 6:
                if k.install(f) is None: presses += 1
            elif x == 6: k.cancel()
            elif x == 7 and r.random() < 0.4: k.restart_esp()
            elif x == 8 and r.random() < 0.4: k.d.power_off(); k.run(r.randrange(10, 3000)); k.d.power_up()
            else: k.install(crc_=r.randrange(1 << 32))
            k.run(r.choice((50, 700, 3000, 6000, 12000)))
        k.d.power_off(); k.run(100); k.d.power_up(); k.run(100000)
        installs += k.count('INSTALL')
        assert not k.bad, (k.bad[:3], [h for h in k.history if h[0] <= k.bad[0][1]][-6:])
        k.d.check(); assert not k.d.heaters.events('on'); k.close()
    return f'{presses} presses accepted, {installs} INSTALLs, each for its press'

# ---- make_update.py ----
def t_make():
    uid = BOARD_ID
    def no(word, img=None, **kw):
        try: update_file(img or new_image(), **kw)
        except mu.Refused as e:
            assert word in str(e), (word, str(e)); return
        raise AssertionError('not refused: ' + word)
    def put(addr, data, img=None):
        b = bytearray(img or new_image()); b[addr:addr + len(data)] = data; return bytes(b)
    no('131072', new_image()[:-4])
    no('neither', put(4, struct.pack('<I', 0x08000301)))
    no("isn't the factory one", put(0x700, b'\0\0\0\0'))
    no('beyond', put(0xC000, b'\0'))
    no('beyond', put(0x17FFF, b'\0'))
    no("isn't the known updater", put(0x18000, b'\0' * 64))
    no("isn't the known updater", put(0x19FFF, b'\0', FULL))
    no('spare', put(0x1A000, b'\0'))
    no('record', put(0x1D800, b'\0'))
    no('record', put(0x1E7FF, b'\0'))
    no('no update command', SRC)
    no('no update command', put(0x4752, bytes(FULL[0x4752:0x4752 + 4] and SRC[0x4752:0x4756])))
    no('23', version='x' * 24)
    no('23', version='caf\xe9')
    assert update_file(SRC, allow_no_command=True)
    a = update_file(new_image()); b = update_file(bu.add_updater(new_image(), UPDATER))
    assert a == b, 'the updater in the image changes the file'
    data = put(0x1E800, b'5HLL' + bytes(60)); data = put(0x1F800, b'x' * 16, data)
    assert update_file(data) == a, 'data pages are part of the file'
    assert a[32:56].split(b'\0')[0] == b'X4L Dry Harder 1.2' and mu.version_text(CMD) == 'X4L Dry Harder 1.1', a[32:56]
    assert len(a) == 64 + len(tu.fw_of(new_image())) and a[64:] == tu.fw_of(new_image())
    assert [update_file(relearn=n)[57] for n in (0, 1, 2, 3)] == [0, 1, 2, 3]
    # the command line, with the 20-byte block dryer.py saves
    with tempfile.TemporaryDirectory() as t:
        img, out, idf = (os.path.join(t, n) for n in ('i.bin', 'o.fpup', 'id.bin'))
        open(img, 'wb').write(data)
        block = struct.pack('<HHI', 128, 32, 0) + uid
        script = os.path.join(HERE, '..', 'wireless', 'make_update.py')
        def cli(blk, *more):
            open(idf, 'wb').write(blk)
            return subprocess.run([sys.executable, script, img, out, '--board-id-file', idf, *more],
                                  capture_output=True, text=True, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        r = cli(block, '--relearn', 'right'); assert r.returncode == 0, r.stderr
        assert 'learned heater lines' in r.stdout and open(out, 'rb').read() == update_file(relearn=2)
        os.remove(out)
        for blk in (uid, block[:19], bytes(20), struct.pack('<HHI', 64, 20, 0) + uid):
            r = cli(blk); assert r.returncode == 1 and 'Not made' in r.stderr and not os.path.exists(out), r
        r = cli(block, '--factory', FACTORY); assert r.returncode == 0 and os.path.basename(FACTORY) in r.stdout, r
    # the real updater takes it
    k = Link(); k.settle(); f = update_file(); assert k.upload(f) is None and k.install(f) is None
    k.phase_in('wait_new', ms=60000); assert k.count('FINISH') == 1; k.phase_in('trial', ms=40000)
    assert installed(k, new_image()); k.check(); k.close()

# ================= the web routes =================
def esphome_src():
    p = os.environ.get('ESPHOME_SRC') or glob.glob(os.path.expanduser(
        '~/.local/share/uv/tools/esphome/lib/python*/site-packages/esphome'))[0]
    assert os.path.isdir(p), p
    return p

FAKE = {
'esphome/core/defines.h': '#pragma once\n',
'esphome/core/hal.h': '#pragma once\n',
'esphome/core/progmem.h': '#pragma once\n#define ESPHOME_F(x) x\n',
'esphome/core/helpers.h': '#pragma once\n',
'esphome/core/string_ref.h': r'''#pragma once
#include <cstring>
#include <cstddef>
namespace esphome {
class StringRef {
 public:
  StringRef() : p_(""), n_(0) {}
  StringRef(const char *p, size_t n) : p_(p), n_(n) {}
  StringRef(const char *p) : p_(p), n_(strlen(p)) {}
  const char *c_str() const { return p_; }
  char operator[](size_t i) const { return p_[i]; }
  size_t size() const { return n_; }
  friend bool operator==(const StringRef &a, const StringRef &b) { return a.n_ == b.n_ && !memcmp(a.p_, b.p_, a.n_); }
  friend bool operator!=(const StringRef &a, const StringRef &b) { return !(a == b); }
 private:
  const char *p_; size_t n_;
};
}
''',
'esphome/components/web_server_idf/web_server_idf.h': r'''#pragma once
// stand-in for ESPHome's ESP32 HTTP server: the same calls, a request made by the test
#include "esphome/core/string_ref.h"
#include <cstdint>
#include <optional>
#include <span>
#include <string>
#include <utility>
#include <vector>
enum http_method { HTTP_GET = 1, HTTP_POST = 3, HTTP_OPTIONS = 6 };
namespace esphome::web_server_idf {
class AsyncWebServerResponse {
 public:
  int code; std::string body;
  void addHeader(const char *, const char *) {}
};
class AsyncWebServerRequest {
 public:
  static constexpr size_t URL_BUF_SIZE = 513;
  http_method method_; std::string url_; size_t content_len_ = 0;
  std::vector<std::pair<std::string, std::string>> headers_;
  int sent_code_ = 0; std::string sent_body_;
  AsyncWebServerResponse response_;
  http_method method() const { return method_; }
  size_t contentLength() const { return content_len_; }
  void url_to(std::span<char, URL_BUF_SIZE> b) const {
    std::string u = url_.substr(0, url_.find('?'));
    size_t n = u.copy(b.data(), URL_BUF_SIZE - 1); b[n] = 0;
  }
  std::optional<std::string> get_header(const char *name) const {
    for (auto &h : headers_) if (h.first == name) return h.second;
    return {};
  }
  size_t get_header_to(const char *name, std::span<char> buf) const {
    auto v = get_header(name);
    if (!v || v->empty()) return 0;
    if (v->size() >= buf.size()) return SIZE_MAX;
    buf[v->copy(buf.data(), v->size())] = 0;
    return v->size();
  }
  std::string arg(const char *name) {
    std::string key = std::string(name) + "=";
    size_t q = url_.find('?');
    while (q != std::string::npos) {
      size_t e = url_.find('&', q + 1);
      std::string p = url_.substr(q + 1, e == std::string::npos ? std::string::npos : e - q - 1);
      if (p.rfind(key, 0) == 0) return p.substr(key.size());
      q = e;
    }
    return "";
  }
  void answer_(int code, const std::string &body) { if (!sent_code_) { sent_code_ = code; sent_body_ = body; } }
  void send(int code, const char * = nullptr, const char *content = nullptr) { answer_(code, content ? content : ""); }
  void send(AsyncWebServerResponse *r) { answer_(r->code, r->body); }
  AsyncWebServerResponse *beginResponse(int code, const char *, const std::string &body) {
    response_.code = code; response_.body = body; return &response_;
  }
  AsyncWebServerResponse *beginResponse(int code, const char *, const uint8_t *d, size_t n) {
    return beginResponse(code, "", std::string((const char *) d, n));
  }
  bool authenticate(const char *username, const char *password) const;
  void requestAuthentication() { answer_(401, ""); }
};
class AsyncWebHandler {
 public:
  virtual ~AsyncWebHandler() {}
  virtual bool canHandle(AsyncWebServerRequest *) const { return false; }
  virtual void handleRequest(AsyncWebServerRequest *) {}
  virtual void handleUpload(AsyncWebServerRequest *, const std::string &, size_t, uint8_t *, size_t, bool) {}
  virtual void handleBody(AsyncWebServerRequest *, uint8_t *, size_t, size_t, size_t) {}
  virtual bool isRequestHandlerTrivial() const { return true; }
};
class AsyncWebServer {
 public:
  AsyncWebServer(uint16_t) {}
  void begin() {}
  void end() {}
  void addHandler(AsyncWebHandler *h) { handlers_.push_back(h); }
  std::vector<AsyncWebHandler *> handlers_;
};
class DefaultHeaders {
 public:
  static DefaultHeaders &Instance() { static DefaultHeaders d; return d; }
  void addHeader(const char *, const char *) {}
};
}
using esphome::web_server_idf::AsyncWebServerRequest;
using esphome::web_server_idf::AsyncWebServerResponse;
using esphome::web_server_idf::AsyncWebHandler;
using esphome::web_server_idf::AsyncWebServer;
using esphome::web_server_idf::DefaultHeaders;
''',
}

def web_lib(any_origin=False):
    name = 'web_any' if any_origin else 'web'
    if name in _libs: return _libs[name]
    src = esphome_src(); root = os.path.join(BUILD, 'fake')
    for path, text in FAKE.items():
        p = os.path.join(root, path); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, 'w').write(text)
    base = os.path.join(root, 'esphome', 'components', 'web_server_base'); os.makedirs(base, exist_ok=True)
    for n in ('web_server_base.h', 'web_server_base.cpp', 'origin.h', 'origin.cpp'):
        shutil.copy(os.path.join(src, 'components', 'web_server_base', n), base)
    idf = open(os.path.join(src, 'components', 'web_server_idf', 'web_server_idf.cpp')).read()
    a = idf.rindex('namespace {', 0, idf.index('// Extract the value of a Digest auth parameter'))
    b = idf.index('void AsyncWebServerRequest::requestAuthentication() const')
    cut = idf[a:b]          # the digest functions, their #endif, and authenticate()
    open(os.path.join(root, 'esphome_auth.inc'), 'w').write('#ifdef USE_WEBSERVER_AUTH_DIGEST\n' + cut)
    flags = ['-DWEB', '-DUSE_ESP32=1', '-DUSE_NETWORK', '-DUSE_WEBSERVER_AUTH', '-DUSE_WEBSERVER_AUTH_DIGEST', '-I', root]
    if any_origin: flags.append('-DUSE_WEBSERVER_ALLOW_ANY_ORIGIN')
    L = compile_lib(name, [os.path.join(HERE, 'esp32_harness.cpp'), os.path.join(COMP, 'updater_core.cpp'),
                           os.path.join(COMP, 'web.cpp'), os.path.join(base, 'web_server_base.cpp'),
                           os.path.join(base, 'origin.cpp')], flags)
    L.w_init.argtypes = [C.c_char_p, C.c_char_p]
    L.w_request.argtypes = [C.c_int, C.c_char_p, C.c_char_p, C.c_char_p, C.c_size_t, C.c_char_p, C.c_size_t, C.c_int]
    L.w_time.argtypes = [C.c_uint32]
    L.w_init(b'tester', b'right-password')
    _libs[name] = L
    return L

def digest(method, uri, user='tester', password='right-password'):
    import hashlib
    h = lambda s: hashlib.md5(s.encode()).hexdigest()
    realm, nonce, nc, cnonce, qop = 'Login Required', 'a' * 32, '00000001', 'b' * 16, 'auth'
    resp = h(f'{h(f"{user}:{realm}:{password}")}:{nonce}:{nc}:{cnonce}:{qop}:{h(f"{method}:{uri}")}')
    return (f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", qop={qop}, nc={nc}, '
            f'cnonce="{cnonce}", response="{resp}"')

def request(L, method, uri, body=b'', auth='good', origin=None, mark=True, cut=-1, **cred):
    h = {'Host': 'dryer.local'}
    if auth == 'good': h['Authorization'] = digest(method, uri, **cred)
    elif auth: h['Authorization'] = auth
    if origin: h['Origin'] = origin
    if mark: h['X-Dryer'] = 'dryer'
    if method == 'POST' and body: h['Content-Type'] = 'application/octet-stream'
    out = C.create_string_buffer(4096)
    code = L.w_request({'GET': 1, 'POST': 3, 'OPTIONS': 6}[method], uri.encode(),
                       ''.join(f'{k}: {v}\n' for k, v in h.items()).encode(), body, len(body), out, 4096, cut)
    return code, out.value.decode()

def t_web():
    import base64, json
    f = update_file(); c = f'{struct.unpack_from("<I", f, 24)[0]:08X}'
    for any_origin in (False, True):
        L = web_lib(any_origin)
        refused = [None, 'Basic ' + base64.b64encode(b'tester:right-password').decode(), 'Digest nonsense',
                   digest('GET', '/dryer', password='wrong'), digest('GET', '/dryer', user='other')]
        routes = [('GET', '/dryer', b''), ('GET', '/dryer/status', b''), ('POST', '/dryer/upload', f),
                  ('POST', f'/dryer/install?crc={c}', b''), ('POST', '/dryer/cancel', b''), ('GET', '/dryer/x', b'')]
        for method, uri, body in routes:
            for auth in refused:
                code, out = request(L, method, uri, body, auth=auth)
                assert code == 401 and not out, (method, uri, auth, code, out)
            assert request(L, method, uri, body, password='wrong')[0] == 401
        assert L.w_begins() == 0 and L.w_blocks() == 0 and L.w_installs() == 0, 'a refused login got through'
        assert request(L, 'GET', '/dryer') == (200, '<!DOCTYPE html>test page')
        st = json.loads(request(L, 'GET', '/dryer/status')[1])
        assert st['phase'] == 'idle' and st['file'] is None and st['can_upload'] and not st['can_install']
        assert request(L, 'GET', '/dryer/x')[0] == 404
        assert request(L, 'GET', '/other', auth=None)[0] == 0, 'another route was taken'
        # changes: POST, our header, our own origin
        for method, uri, body in routes[2:5]:
            assert request(L, method, uri, body, mark=False)[0] == 403
            for origin in ('http://evil.example', 'http://dryer.local.evil.example', 'null', 'http://' + 'a' * 200):
                assert request(L, method, uri, body, origin=origin)[0] == 403, (uri, origin, any_origin)
        for uri in ('/dryer/upload', f'/dryer/install?crc={c}', '/dryer/cancel'):
            assert request(L, 'GET', uri)[0] == 404, 'a change by GET'
        assert L.w_begins() == 0 and L.w_blocks() == 0 and L.w_installs() == 0, 'a refused request got through'
        # too big: refused before anything is stored
        code, out = request(L, 'POST', '/dryer/upload', bytes(100000))
        assert code == 409 and 'too big' in out and L.w_blocks() == 0, (code, out)
        code, out = request(L, 'POST', '/dryer/upload', b'')
        assert code == 409 and 'Nothing was received' in out, (code, out)
        # a browser that goes half way, then a whole upload
        assert request(L, 'POST', '/dryer/upload', f, cut=4000)[0] == -1 and L.w_blocks() == 1
        for origin in ('http://dryer.local', None):
            assert request(L, 'POST', '/dryer/upload', f, origin=origin) == (200, '{"ok":true}')
        st = json.loads(request(L, 'GET', '/dryer/status')[1])
        assert st['file']['crc'] == c and st['file']['version'] == 'X4L Dry Harder 1.2' and st['can_install'], st
        assert L.w_installs() == 0
        for bad in ('', 'zz', '1234', c + '0', '00000000'):
            assert request(L, 'POST', '/dryer/install?crc=' + bad)[0] == 409, bad
        assert request(L, 'POST', f'/dryer/install?crc={c}', origin='http://dryer.local') == (200, '{"ok":true}')
        assert L.w_installs() == 1
        assert request(L, 'POST', '/dryer/upload', f)[0] == 409, 'upload during an update'
        assert request(L, 'POST', '/dryer/cancel')[0] == 200
    return 'with the default origin rule and with allowed_origins "*"'

TESTS = ['make', 'web', 'refusals', 'full', 'lost', 'corrupt', 'dup', 'mixed', 'wrongboard', 'wrongpage', 'busy',
         'noupdater', 'esp_early', 'esp_sending', 'esp_late', 'power_sending', 'power_installing', 'cancel',
         'never_answers', 'mute', 'found', 'hold_cap', 'found_cancel', 'deaf', 'quiet', 'version', 'rename', 'press', 'fuzz']

if __name__ == '__main__':
    names = sys.argv[1:] or TESTS
    if names == ['list']: print(' '.join(TESTS)); sys.exit(0)
    failed = []; T = time.time()
    for n in names:
        t = time.time()
        try:
            note = globals()['t_' + n]()
            print(f'PASS {n} ({time.time() - t:.0f} s)' + (f': {note}' if note else ''), flush=True)
        except Exception as e:
            failed.append(n)
            where = ' < '.join(f'{x.name}:{x.lineno}' for x in reversed(traceback.extract_tb(e.__traceback__)[-4:]))
            print(f'FAIL {n} ({time.time() - t:.0f} s) [{where}]: {type(e).__name__}: {str(e)[:600]}', flush=True)
    shutil.rmtree(BUILD, ignore_errors=True)
    print(f'{len(names) - len(failed)} passed, {len(failed)} failed, {time.time() - T:.0f} s')
    sys.exit(1 if failed else 0)
