# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Board-level peripheral models attached to the Dryer emulator."""
import struct

class GPIO:
    def __init__(self, d, base, name):
        self.d, self.base, self.name = d, base, name
        self.octl = 0
        self.listeners = []
        self.ext = {}               # pin -> 0/1 driven from outside (None = not driven)
        d.periph_write[base + 0x0C] = self._w_octl
        d.periph_write[base + 0x10] = self._w_bop
        d.periph_write[base + 0x14] = self._w_bc
        d.periph_read[base + 0x08] = self._r_istat
        d.periph_read[base + 0x0C] = lambda v: self.octl
    def _changed(self):
        for f in self.listeners: f(self.octl)
    def _w_octl(self, v): self.octl = v & 0xffff; self._changed()
    def _w_bop(self, v):
        self.octl = (self.octl | (v & 0xffff)) & ~((v >> 16) & 0xffff) & 0xffff; self._changed()
    def _w_bc(self, v): self.octl &= ~v & 0xffff; self._changed()
    def _r_istat(self, v):
        s = self.octl
        for pin, lvl in self.ext.items():
            if callable(lvl): lvl = lvl()
            if lvl is None: continue
            s = (s | (1 << pin)) if lvl else (s & ~(1 << pin))
        return s

def crc8(data):
    c = 0xFF
    for b in data:
        c ^= b
        for _ in range(8): c = ((c << 1) ^ 0x31) & 0xFF if c & 0x80 else (c << 1) & 0xFF
    return c

class I2CSlave:
    """Bit-level I2C slave on two bit-banged GPIO lines."""
    ADDR = 0
    def __init__(self, gpio, scl, sda, name):
        self.g, self.scl, self.sda, self.name = gpio, scl, sda, name
        self.prev = (1, 1)
        self.state = 'idle'; self.bitn = 0; self.byte = 0
        self.drive_low = False
        self.rx = []; self.tx = []; self.reading = False
        self.addressed = False
        self.transactions = 0; self.measurements = 0; self.fail = False; self.acking = False; self.master_ack = True
        gpio.listeners.append(self._update)
        gpio.ext[sda] = lambda: (0 if self.drive_low else None)
    def read_bytes(self): return []
    def on_write(self, data): pass
    def _end(self):
        if self.rx: self.transactions += 1; self.last_cmd = list(self.rx); self.on_write(self.rx)
        self.state = 'idle'; self.drive_low = False; self.acking = False
    def _drive_bit(self):
        b = self.tx[self.txi] if self.txi < len(self.tx) else 0xFF
        self.drive_low = not (b >> (7 - self.bitn) & 1)

    def _update(self, octl):
        c = octl >> self.scl & 1; dm = octl >> self.sda & 1     # master's view of the lines
        pc, pd = self.prev
        self.prev = (c, dm)
        if self.fail: return
        if pc and c and pd and not dm and not self.drive_low:      # START / repeated start
            self.state = 'addr'; self.bitn = 0; self.byte = 0; self.drive_low = False; self.rx = []
            return
        if pc and c and not pd and dm:                             # STOP
            self._end(); return
        if self.state == 'idle': return
        if not pc and c:                                           # SCL rising: sample
            if self.state in ('addr', 'wr') and self.bitn < 8:
                self.byte = (self.byte << 1) | dm; self.bitn += 1
            elif self.state == 'rd' and self.bitn == 8:            # master ACK/NACK
                self.master_ack = (dm == 0)
        elif pc and not c:                                         # SCL falling: drive
            if self.state in ('addr', 'wr'):
                if self.bitn == 8 and not getattr(self, 'acking', False):
                    ok = True
                    if self.state == 'addr':
                        ok = (self.byte >> 1) == self.ADDR
                        self.reading = bool(self.byte & 1)
                    else:
                        self.rx.append(self.byte)
                    self.drive_low = ok; self.acking = True
                    if not ok: self.state = 'idle'
                elif getattr(self, 'acking', False):
                    self.acking = False; self.drive_low = False
                    if self.state == 'addr' and self.reading:
                        self.state = 'rd'; self.tx = self.read_bytes(); self.txi = 0; self.bitn = 0
                        self.measurements += 1
                        self._drive_bit()
                    else:
                        self.state = 'wr'; self.bitn = 0; self.byte = 0
            elif self.state == 'rd':
                if self.bitn < 8:
                    self.bitn += 1
                    if self.bitn == 8: self.drive_low = False     # release for master ACK
                    else: self._drive_bit()
                else:
                    self.txi += 1; self.bitn = 0
                    if getattr(self, 'master_ack', True): self._drive_bit()
                    else: self.state = 'idle'; self.drive_low = False

class AHT20(I2CSlave):
    """AHT30 temperature/humidity sensor (the dryer's part; same protocol as the AHT20)."""
    ADDR = 0x38
    def __init__(self, *a):
        super().__init__(*a); self.temp_c = 25.0; self.rh = 40.0
    def read_bytes(self): return self.raw()
    def raw(self):
        t = round((self.temp_c + 50.0) / 200.0 * (1 << 20)); t = max(0, min((1 << 20) - 1, t))
        h = round(self.rh / 100.0 * (1 << 20)); h = max(0, min((1 << 20) - 1, h))
        b = [0x1C, h >> 12 & 0xFF, h >> 4 & 0xFF, (h & 0xF) << 4 | (t >> 16 & 0xF), t >> 8 & 0xFF, t & 0xFF]
        return b + [crc8(b)]

class LCD(I2CSlave):
    """Segment-LCD driver at 8-bit address 0x7E; keeps the 20-byte display RAM."""
    ADDR = 0x3F
    def __init__(self, gpio):
        super().__init__(gpio, 10, 11, 'LCD')
        self.frames = 0; self.ram = bytes(20); self.cmds = []
    def on_write(self, data):
        if len(data) == 21 and data[0] == 0:
            self.ram = bytes(data[1:]); self.frames += 1
        else:
            self.cmds.append(list(data))

class Keys:
    """Touch keys on PA2 (chamber), PA3 (down), PA4 (up), PA5 (set). Active high."""
    PINS = {'chamber': 2, 'down': 3, 'up': 4, 'set': 5}
    def __init__(self, gpio):
        self.held = set()
        for name, pin in self.PINS.items():
            gpio.ext[pin] = (lambda n=name: 1 if n in self.held else 0)

def attach(d):
    d.gpa = GPIO(d, 0x40010800, 'A'); d.gpb = GPIO(d, 0x40010C00, 'B')
    d.lcd = LCD(d.gpb)
    d.sensL = AHT20(d.gpb, 12, 13, 'L'); d.sensR = AHT20(d.gpb, 14, 15, 'R')
    d.keys = Keys(d.gpa)
    return d
