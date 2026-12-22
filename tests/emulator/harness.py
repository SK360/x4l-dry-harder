# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Convenience wrapper: firmware + board models + heater ADC injection."""
import struct
from emu import Dryer
import periph, ntc

class Board:
    def __init__(self, image, tL=25.0, tR=25.0, rhL=40, rhR=40, heat=28):
        d = self.d = periph.attach(Dryer(image))
        d.run_ms(20)
        self.tbl = ntc.table(d); self.codes = {}
        self.heatL = self.heatR = heat
        d.sensL.temp_c, d.sensR.temp_c, d.sensL.rh, d.sensR.rh = tL, tR, rhL, rhR
        d.on_ms = [self._adc] + list(getattr(self, 'extra', []))
    fine = False                 # True: heater readings in 0.1 C steps like the real dryer (else whole degrees)
    def _code(self, t):
        if self.fine:
            if not hasattr(self, '_fine_tab'):
                import bisect
                pts = sorted({ntc.temp_from_r(self.tbl, 4700 * a // (4096 - a)): a for a in range(1, 4095)}.items())
                self._fine_tab = ([p[0] for p in pts if p[0] != -0x8000], [p[1] for p in pts if p[0] != -0x8000])
                self._bisect = bisect.bisect_left
            ts, ads = self._fine_tab
            i = min(max(self._bisect(ts, t * 10), 1), len(ts) - 1)
            return ads[i] if abs(ts[i] - t * 10) <= abs(ts[i - 1] - t * 10) else ads[i - 1]
        k = round(t)
        if k not in self.codes: self.codes[k] = ntc.adc_for_temp(self.tbl, k)
        return self.codes[k]
    def _adc(self, d):
        if d.ms % 10: return
        a, b = self._code(self.heatL), self._code(self.heatR)
        d.mu.mem_write(0x20000644, struct.pack('<30I', *([a, b] * 15)))
    def run(self, ms): self.d.run_ms(ms)
    @property
    def lcd(self): return self.d.lcd.ram
    def press(self, *keys, hold=150, gap=150):
        self.d.keys.held = set(keys); self.run(hold)
        self.d.keys.held = set(); self.run(gap)
