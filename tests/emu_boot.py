# X4L: Dry Harder - MIT license (see LICENSE)
"""emu.Dryer extended to test a serial updater: restarts, watchdog, power cuts, serial both ways,
flash that changes under running code, protected pages, chip ID and a heater watch.

    import emu_boot as eb
    d = eb.Dryer(flash_bytes, on_crash='hang')     # powered up, board models attached (d.keys, d.lcd)
    d.chip_id = bytes(range(1, 13))
    d.flash_load(0x08018000, updater_bin)          # host-side load, not a flash operation
    d.run_ms(100); d.serial.send(b'hello'); d.run_until(lambda: b'OK' in d.serial.tx, 2000)
    d.cut_power(after=3, during=True, seed=1)      # 3 more flash ops complete, the 4th is half done
    d.run_ms(5000); assert not d.powered           # run_ms returns early (False) at the cut
    d.power_up(); d.run_ms(2000)                   # continue with the flash as it was left
    d.check()                                      # no violations / flash errors / crashes / clock errors
    assert not d.heaters.events('on')

RUNNING    run_ms(ms) -> False if power was cut.  run_until(pred, max_ms) -> bool (checked each ms).
           d.ms is emulated time and never goes back.  d.on_ms (list of fn(d)), d.at(addr, fn) work.
RESTARTS   power_off(), power_up().  Software reset (AIRCR) and the watchdog act by themselves.
           d.resets = [(ms, 'power'|'software'|'watchdog')].  d.powered, d.hung.
CRASHES    d.crashes = [(ms, reason, pc)].  on_crash='raise' (default) raises eb.Crash;
           'hang' leaves the CPU stopped until the watchdog (if started) or power_up().
FLASH      d.flash_image(), d.flash_load(addr, data).  d.flash_ops = page erases + programmed
           words/halfwords so far; d.ops = [(kind, addr, ms)].  d.flash_errors (rejected writes).
           erase_us / program_us: constructor arguments or attributes (0 = instant).
POWER CUT  cut_power(after=N, during=False, seed=0): N more operations complete, then power fails
           as the next one starts (during=True: that one is left half done).  cancel_cut().
PROTECTION d.protect: ranges nobody may write.  d.protect_updater: ranges code running in
           d.updater_range (or RAM) may not write.  Ranges are (start, end) INCLUSIVE.
           d.violations = [(kind, addr, ms, pc)].  The write still happens, as on the chip.
SERIAL     d.serial.send(data, baud=115200, gap_us=0, delay_ms=0); d.serial.pending().
           d.serial.tx (every byte sent), d.serial.tx_log [(us, byte)], d.serial.read() (new bytes
           that have finished arriving), d.serial.lost [(us, byte, why)] why: overrun/rx-off/baud/off.
HEATERS    d.heaters.state[9|10] in 'off','float','on'.  d.heaters.log [(ms, pin, state, why)].
           d.heaters.events('on'|'float', since=0) -> entries into that state at or after ms `since`.
OTHER      d.chip_id (12 bytes at 0x1FFFF7E8).  d.clock_errors: register use with its clock off.
           eb.Board(image, ...) is harness.Board on this emulator (heater thermistor readings).

WRITING THE UPDATER (strict=True): enable the RCU clocks, set the AFIO USART0 remap, PB6 as AF
output, PB7 as input, and a BAUD that matches the CURRENT clock (8 MHz after any reset).

NOT LIKE THE CHIP: 30000 instructions make 1 ms whatever the clock or flash wait states; time and
SysTick/STAT values move in steps between slices (up to 1 ms in a long loop); TBE/TC are always
ready (transmitted bytes are only time-stamped); only the SysTick interrupt exists (no NVIC, no
fault handlers, no DWT, no general timers as delays, WFI does not sleep); after an erase started
in an IT block the code up to the next branch runs before the erase time passes, and after a
programmed word up to 16 (200) instructions do; partial flash results are stable, not flaky.
"""
import math, os, random, struct, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build  # noqa: E402,F401  (finds the kit and our other folders)
from unicorn import *
from unicorn.arm_const import *
import emu, periph, ntc, harness

FLASH, FSIZE, PAGE, RAM = 0x08000000, 0x20000, 0x800, 0x20000000
MAGIC = 0x30000000        # SysTick return address. Unmapped (emu.py's 0x0801FFF0 is inside the settings page).
Q = 30000                 # instructions per emulated ms, the same as emu.py
KPU = Q / 1000.0          # instruction units per microsecond

# GD32F30x facts below that are FROM MEMORY, not checked against the manual or a chip:
#  - flash timing: 45 ms per page erase, 40 us per word or halfword (order of the datasheet's figures)
#  - 32 KB SRAM on the CB part; IRC8M 8 MHz, IRC40K 40 kHz, HXTAL 8 MHz on this board
#  - RCU_CFG0 PLL field layout; reset-cause bits; EPRSTF (pin reset) being set by every reset
ERASE_US, PROGRAM_US = 45000, 40
RSTSCK = 0x40021024
PORF, EPRF, SWF, FWDGTF, RSTFC = 1 << 27, 1 << 26, 1 << 28, 1 << 29, 1 << 24
FMC_STAT, FMC_CTL, FMC_ADDR = 0x4002200C, 0x40022010, 0x40022014
BUSY, PGERR, ENDF = 1, 4, 1 << 5
ST_CTL, ST_LOAD, ST_VAL, VTOR, AIRCR = 0xE000E010, 0xE000E014, 0xE000E018, 0xE000ED08, 0xE000ED0C
U_STAT, U_DATA, U_BAUD, U_CTL0, U_CTL2 = (0x40013800 + o for o in (0, 4, 8, 0x0C, 0x14))
DMA4_CTL, DMA4_CNT, DMA4_MADDR = 0x40020058, 0x4002005C, 0x40020064
# base address -> (RCU enable register, bit): writes are ignored and reads give 0 while the clock is off
GATES = {0x40010000: (0x40021018, 0), 0x40010800: (0x40021018, 2), 0x40010C00: (0x40021018, 3),
         0x40012400: (0x40021018, 9), 0x40012C00: (0x40021018, 11), 0x40013800: (0x40021018, 14),
         0x40020000: (0x40021014, 0)}
FACTORY_TRAPS = (0x0800025A, 0x0800142C, 0x080010C4, 0x08001170, 0x08002604, 0x08002606, 0x080035D0)

class Crash(RuntimeError):
    pass

class Serial:
    """The far end of the serial wires."""
    def __init__(self, d):
        self.d = d; self.baud = 115200
        self.tx = bytearray(); self.tx_log = []; self.tx_bad = []; self.lost = []
        self.queue = []; self.qi = 0; self._rx_free = 0.0; self._tx_free = 0.0; self._read = 0
    def send(self, data, baud=None, gap_us=0, delay_ms=0):
        baud = baud or self.baud
        byte_us = 10e6 / baud
        t = max(self.d.now_us + delay_ms * 1000, self._rx_free)
        for b in bytes(data):
            t += byte_us
            self.queue.append((t, b, baud))
            t += gap_us
        self._rx_free = t
    def pending(self):
        return len(self.queue) - self.qi
    def read(self):
        now = self.d.now_us; i = self._read
        while i < len(self.tx_log) and self.tx_log[i][0] <= now: i += 1
        out = bytes(b for _, b in self.tx_log[self._read:i]); self._read = i
        return out
    def _sent(self, b, baud):
        t = max(self.d.now_us, self._tx_free) + 10e6 / baud
        self._tx_free = t
        self.tx.append(b); self.tx_log.append((t, b))

class HeaterWatch:
    """PA9 / PA10: 'off' (held low), 'float' (nothing drives it), 'on' (could be driving the heater)."""
    def __init__(self, d):
        self.d = d; self.state = {9: None, 10: None}; self.log = []
    def update(self):
        d = self.d
        for pin in (9, 10):
            s, why = self._eval(pin) if d.powered else ('off', 'no power')
            if s != self.state[pin]:
                self.state[pin] = s; self.log.append((d.ms, pin, s, why))
    def _eval(self, pin):
        r = self.d.regs
        nib = (r.get(0x40010804, 0x44444444) >> (4 * (pin - 8))) & 0xF
        md, cnf = nib & 3, nib >> 2
        high = self.d.gpa.octl >> pin & 1
        if md == 0:
            if cnf == 2: return ('on', 'pull-up') if high else ('off', 'pull-down')
            return 'float', 'input'
        if cnf < 2:
            if not high: return 'off', 'gpio low'
            return ('float', 'open drain released') if cnf == 1 else ('on', 'gpio high')
        ch = pin - 8                                      # PA9 = TIMER0 CH1, PA10 = CH2
        en = r.get(0x40012C20, 0) >> (4 * ch)
        if not (r.get(0x40012C44, 0) & 0x8000 and en & 1): return 'float', 'timer output disabled'
        mode = (r.get(0x40012C18, 0) >> 12) & 7 if ch == 1 else (r.get(0x40012C1C, 0) >> 4) & 7
        cv = r.get(0x40012C34 + 4 * ch, 0); car = r.get(0x40012C2C, 0xFFFF)
        inverted = bool(en & 2)
        if mode in (4, 5): active = (mode == 5) != inverted
        elif mode == 6: active = (cv <= car) if inverted else (cv > 0)
        elif mode == 7: active = (cv > 0) if inverted else (cv <= car)
        else: active = bool(cv)                           # match modes: assume the worst
        return ('on', f'timer compare {cv}') if active else ('off', 'timer inactive')
    def events(self, state, since=0):
        return [e for e in self.log if e[2] == state and e[0] >= since]

class Dryer(emu.Dryer):
    INSNS_PER_MS = Q

    def __init__(self, image, trace=False, on_crash='raise', ram_fill=0xA5, ram_size=0x8000,
                 chip_id=bytes.fromhex('464f4b4544525945522d4944'), erase_us=ERASE_US, program_us=PROGRAM_US,
                 strict=True):
        image = bytes(image)
        assert len(image) <= FSIZE
        image += b'\xff' * (FSIZE - len(image))
        self.on_crash, self.ram_fill, self.ram_size = on_crash, ram_fill, ram_size
        self.erase_us, self.program_us, self.strict = erase_us, program_us, strict
        self.ms = 0; self.used = 0; self.powered = False; self.hung = False; self._runs = 0
        super().__init__(image, trace)
        mu = self.mu
        mu.mem_unmap(RAM, 0x10000); mu.mem_map(RAM, ram_size)
        for base in (FLASH, 0): mu.mem_protect(base, FSIZE, UC_PROT_READ | UC_PROT_EXEC)
        mu.mem_protect(0x1FFFF000, 0x1000, UC_PROT_READ)
        mu.hook_add(UC_HOOK_MEM_WRITE_PROT, self._wprot)
        mu.mem_write(0x1FFFF7E2, struct.pack('<H', ram_size // 1024))
        self.chip_id = chip_id
        self.on_ms = []
        self.serial = Serial(self)
        self.protect = [(0x08000000, 0x080007FF), (0x08018000, 0x08019FFF)]
        self.protect_updater = [(0x0801E800, 0x0801FFFF)]
        self.updater_range = (0x08018000, 0x08019FFF)
        self.violations = []; self.crashes = []; self.clock_errors = []; self.resets = []
        self.flash_ops = 0; self.ops = []
        self._cut = None; self._cut_now = False
        self.heaters = HeaterWatch(self)
        periph.attach(self)
        for g in (self.gpa, self.gpb): g.listeners.append(lambda octl: self.heaters.update())
        self.periph_read[U_STAT] = self._r_ustat
        self.periph_read[U_DATA] = self._r_udata
        self.power_up()

    # ================= restart =================
    @property
    def now_us(self):
        return self.ms * 1000 + self.used / KPU

    @property
    def chip_id(self):
        return bytes(self.mu.mem_read(0x1FFFF7E8, 12))
    @chip_id.setter
    def chip_id(self, v):
        assert len(v) == 12
        self.mu.mem_write(0x1FFFF7E8, bytes(v))

    def power_off(self):
        if not self.powered: return
        self.powered = False; self._reset_state()
        self.heaters.update()
        self.mu.emu_stop()

    def power_up(self):
        if self.powered: self.power_off()
        self.powered = True
        fill = bytes([self.ram_fill]) * self.ram_size
        self.mu.mem_write(RAM, fill)
        self.lcd.ram = bytes(20)
        self._restart('power')

    def _reset_state(self):
        """Peripherals and emulator bookkeeping back to reset values (not RAM, not flash)."""
        rst = self.regs.get(RSTSCK, 0)
        self.regs.clear()
        self.regs[RSTSCK] = rst
        self.regs[FMC_CTL] = 0x80
        for a in (0x40010800, 0x40010804, 0x40010C00, 0x40010C04): self.regs[a] = 0x44444444
        self.regs[0x40012C2C] = 0xFFFF
        self.regs[0x40021014] = 0x14
        self.fmc_unlocked = False; self._keys = []; self._key_dead = False
        self.stall = 0.0; self.busy_until = 0.0
        self._redo = None; self._in_handler = False; self._flash_at = -1e9
        self.tick_pend = False; self.tick_acc = 0.0
        self._st_start = 0.0; self._st_seen = 0
        self._wdg_end = None; self._wdg_open = False; self._wdg_psc = 0; self._wdg_rld = 0xFFF
        self._dma_len = 0
        self._rxne = False; self._ore = False; self._ferr = False; self._rxbyte = 0; self._sr_read = False
        self._reset_req = None; self.hung = False
        if hasattr(self, 'gpa'):
            for g in (self.gpa, self.gpb): g.octl = 0
            for s in (self.lcd, self.sensL, self.sensR):
                s.prev = (1, 1); s.state = 'idle'; s.drive_low = False; s.acking = False
                s.bitn = 0; s.byte = 0; s.rx = []

    def _restart(self, cause):
        self._reset_state()
        old = self.regs[RSTSCK]
        self.regs[RSTSCK] = (PORF | EPRF) if cause == 'power' else \
            old | EPRF | (SWF if cause == 'software' else FWDGTF)
        mu = self.mu
        mu.reg_write(UC_ARM_REG_XPSR, 0x01000000)
        for r in range(UC_ARM_REG_R0, UC_ARM_REG_R0 + 13): mu.reg_write(r, 0xA5A5A5A5)
        for r in (UC_ARM_REG_PRIMASK, UC_ARM_REG_FAULTMASK, UC_ARM_REG_BASEPRI, UC_ARM_REG_CONTROL,
                  UC_ARM_REG_FPSCR): mu.reg_write(r, 0)
        for r in range(32): mu.reg_write(UC_ARM_REG_S0 + r, 0)
        sp, rst = struct.unpack('<II', mu.mem_read(0, 8))
        mu.reg_write(UC_ARM_REG_SP, sp & ~3)
        mu.reg_write(UC_ARM_REG_LR, 0xFFFFFFFF)
        self.pc = rst | 1
        mu.ctl_flush_tb()
        self.resets.append((self.ms, cause))
        self.heaters.update()

    # ================= registers =================
    def _clock_on(self, a):
        g = GATES.get(a & ~0x3FF)
        return not (g and self.strict) or bool(self.regs.get(g[0], 0) >> g[1] & 1)

    def _r(self, uc, off, size, ud):
        a = 0x40000000 + off; self.acc[('R', a)] += 1
        if not self._clock_on(a):
            self.clock_errors.append(('read', a, self.ms)); return 0
        if a == RSTSCK:
            v = self.regs.get(a, 0); return v | ((v & 1) << 1)
        if a == FMC_STAT:
            return self.regs.get(a, 0) | (BUSY if self.now_us < self.busy_until else 0)
        return self._rd(a, size)

    def _w(self, uc, off, size, val, ud):
        a = 0x40000000 + off; self.acc[('W', a)] += 1
        if not self._clock_on(a):
            self.clock_errors.append(('write', a, self.ms)); return
        if a == RSTSCK:
            old = self.regs.get(a, 0)
            self.regs[a] = (old & 0xFC000000 & (0 if val & RSTFC else 0xFFFFFFFF)) | (val & 1); return
        if a == FMC_STAT:
            self.regs[a] = self.regs.get(a, 0) & ~(val & (PGERR | 0x10 | ENDF)); return
        if a == 0x40022008: self.violations.append(('option-bytes', a, self.ms, self._pc()))
        if a == 0x40003000: self._fwdgt(val); return
        if a in (0x40003004, 0x40003008):
            if self._wdg_open:
                if a == 0x40003004: self._wdg_psc = val & 7
                else: self._wdg_rld = val & 0xFFF
                self.regs[a] = val
            return
        self.regs[a] = val
        if a == DMA4_CTL and val & 1: self._dma_len = self.regs.get(DMA4_CNT, 0)
        if a == U_DATA: self._uart_tx(val & 0xFF)
        f = self.periph_write.get(a)
        if f: f(val)
        if a in (0x40010800, 0x40010804) or 0x40012C00 <= a < 0x40012C48: self.heaters.update()

    def _sr(self, uc, off, size, ud):
        a = 0xE0000000 + off; self.acc[('R', a)] += 1
        v = self.regs.get(a, 0)
        if a == ST_CTL:
            v &= 7
            if v & 1:
                n = int((self.now_us - self._st_start) / self._tick_us())
                if n > self._st_seen: v |= 1 << 16
                self._st_seen = n
        elif a == ST_VAL:
            v = 0
            if self.regs.get(ST_CTL, 0) & 1:
                per = self._tick_us(); frac = ((self.now_us - self._st_start) % per) / per
                load = self.regs.get(ST_LOAD, 0) & 0xFFFFFF
                v = load - int(frac * (load + 1))
        elif a == AIRCR:
            v = 0xFA050000
        return v

    def _sw(self, uc, off, size, val, ud):
        a = 0xE0000000 + off; self.acc[('W', a)] += 1
        if a == AIRCR:
            if val >> 16 == 0x05FA and val & 4:
                self._reset_req = 'software'; self.mu.emu_stop()
            return
        if a == ST_VAL or (a == ST_CTL and val & 1 and not self.regs.get(a, 0) & 1):
            self._st_start = self.now_us; self._st_seen = 0
        self.regs[a] = val

    def _fwdgt(self, v):
        v &= 0xFFFF
        self._wdg_open = v == 0x5555
        if v == 0xCCCC or (v == 0xAAAA and self._wdg_end is not None):
            # timeout = (reload+1) * divider / 40 kHz; dividers 4,8,...,256
            self._wdg_end = self.now_us + (self._wdg_rld + 1) * min(4 << self._wdg_psc, 256) * 25.0

    # ================= clocks and SysTick =================
    def clocks(self):
        """(AHB Hz, APB2 Hz) from RCU_CFG0."""
        c = self.regs.get(0x40021004, 0)
        sw = c & 3
        sys_hz = 8e6
        if sw == 2:
            mf = (c >> 18 & 0xF) | (c >> 27 & 1) << 4
            mult = mf + 1 if mf >= 16 else min(mf + 2, 16)
            src = 8e6 / (2 if c >> 17 & 1 else 1) if c >> 16 & 1 else 4e6
            sys_hz = src * mult
        ahb = sys_hz / (1, 1, 1, 1, 1, 1, 1, 1, 2, 4, 8, 16, 64, 128, 256, 512)[c >> 4 & 0xF]
        return ahb, ahb / (1, 1, 1, 1, 2, 4, 8, 16)[c >> 11 & 7]

    def _tick_us(self):
        ahb = self.clocks()[0]
        if not self.regs.get(ST_CTL, 0) & 4: ahb /= 8
        return ((self.regs.get(ST_LOAD, 0) & 0xFFFFFF) + 1) * 1e6 / ahb

    def _irq_tick_on(self):
        return self.regs.get(ST_CTL, 0) & 3 == 3 and self.regs.get(ST_LOAD, 0) & 0xFFFFFF

    # ================= serial =================
    def _pin(self, port_ctl0, pin):
        return (self.regs.get(port_ctl0, 0x44444444) >> (4 * pin)) & 0xF

    def _uart_baud(self):
        div = self.regs.get(U_BAUD, 0) & 0xFFFF
        return self.clocks()[1] / div if div else 0

    def _uart_route(self, rx):
        """None if the pin and peripheral are set up to move bytes, else why not."""
        c0 = self.regs.get(U_CTL0, 0)
        if not c0 & 0x2000: return 'usart off'
        if not c0 & (4 if rx else 8): return 'direction off'
        if not self.strict: return None
        if not self.regs.get(0x40010004, 0) & 4: return 'no AFIO remap to PB6/PB7'
        if not self._clock_on(0x40010C00): return 'GPIOB clock off'
        n = self._pin(0x40010C00, 7 if rx else 6)
        if rx and n & 3: return 'PB7 not an input'
        if not rx and not (n & 3 and n >> 2 >= 2): return 'PB6 not an alternate output'
        return None

    def _uart_tx(self, b):
        why = self._uart_route(False)
        fw = self._uart_baud()
        if not why and self.strict and (not fw or abs(fw - self.serial.baud) / self.serial.baud > 0.03):
            why = f'baud {fw:.0f}'
        if why: self.serial.tx_bad.append((self.now_us, b, why))
        else: self.serial._sent(b, self.serial.baud)

    def _r_ustat(self, v):
        v = (v | 0xC0) & ~0x2A
        if self._rxne: v |= 0x20
        if self._ore: v |= 0x08
        if self._ferr: v |= 0x02
        self._sr_read = True
        return v

    def _r_udata(self, v):
        self._rxne = False
        if self._sr_read: self._ore = self._ferr = False
        self._sr_read = False
        return self._rxbyte

    def _dma_takes(self):
        return (self.regs.get(DMA4_CTL, 0) & 1 and self.regs.get(U_CTL2, 0) & 0x40
                and self.regs.get(DMA4_CNT, 0) > 0)

    def _deliver(self):
        s = self.serial; now = self.now_us + 1e-6
        while s.qi < len(s.queue) and s.queue[s.qi][0] <= now:
            t, b, baud = s.queue[s.qi]; s.qi += 1
            if not self.powered: s.lost.append((t, b, 'off')); continue
            if self._uart_route(True): s.lost.append((t, b, 'rx-off')); continue
            fw = self._uart_baud()
            if self.strict and (not fw or abs(fw - baud) / baud > 0.03):
                s.lost.append((t, b, 'baud')); self._ferr = True; b ^= 0x5A
            if self._dma_takes():
                cnt = self.regs[DMA4_CNT]; size = max(self._dma_len, cnt)
                a = self.regs.get(DMA4_MADDR, 0) + size - cnt
                if RAM <= a < RAM + self.ram_size: self.mu.mem_write(a, bytes([b]))
                cnt -= 1
                if cnt == 0 and self.regs[DMA4_CTL] & 0x20: cnt = size      # circular
                self.regs[DMA4_CNT] = cnt
            elif self._rxne:
                self._ore = True; s.lost.append((t, b, 'overrun'))
            else:
                self._rxbyte = b; self._rxne = True

    # ================= flash =================
    def _pc(self):
        return self.mu.reg_read(UC_ARM_REG_PC)

    def flash_load(self, addr, data):
        """Put bytes into flash from outside (like an ST-Link): no operation counted, no checks."""
        assert FLASH <= addr and addr + len(data) <= FLASH + FSIZE
        self._put(addr, bytes(data))

    def _put(self, a, data):
        off = a - FLASH
        for base in (FLASH, 0):
            self.mu.mem_write(base + off, data)
            self.mu.ctl_remove_cache(base + off, base + off + len(data))

    def flash_image(self):
        return bytes(self.mu.mem_read(FLASH, FSIZE))

    def cut_power(self, after, during=False, seed=0):
        self._cut = (self.flash_ops + after, during, seed)

    def cancel_cut(self):
        self._cut = None

    def _guard(self, kind, a, n):
        pc = self._pc()
        lists = [self.protect]
        lo, hi = self.updater_range
        if lo <= pc <= hi or pc >= RAM: lists.append(self.protect_updater)
        if any(a <= e and a + n - 1 >= s for r in lists for s, e in r):
            self.violations.append((kind, a, self.ms, pc))

    def _flash_op(self, kind, a, old, new):
        """One erase or program operation that the controller accepted; applies power cuts and time."""
        if self._cut and self.flash_ops >= self._cut[0]:
            _, during, seed = self._cut; self._cut = None
            if during:
                self._put(a, partial(kind, old, new, seed))
                self.ops.append(('cut-' + kind, a, self.ms))
            self._cut_now = True; self.mu.emu_stop()
            return
        self._put(a, new)
        self.flash_ops += 1
        self.ops.append((kind, a, self.ms))
        dur = self.erase_us if kind == 'erase' else self.program_us
        if dur:
            if self._pc() < RAM:                  # running from flash: the CPU waits
                self.stall += dur * KPU
            else:                                 # running from RAM: BUSY, code carries on
                self.busy_until = max(self.busy_until, self.now_us) + dur
        self.regs[FMC_STAT] = self.regs.get(FMC_STAT, 0) | ENDF

    def _fmc_key(self, v):
        if self._key_dead: return
        self._keys = (self._keys + [v])[-2:]
        want = [0x45670123, 0xCDEF89AB]
        if self.fmc_unlocked: return
        if self._keys != want[:len(self._keys)]:
            self._key_dead = True                 # a wrong key locks the controller until reset
        elif len(self._keys) == 2:
            self.fmc_unlocked = True; self.regs[FMC_CTL] &= ~0x80

    def _fmc_ctl(self, v):
        if self._redo and self._redo[2] < self._runs:   # the store that started an erase, executing again
            redo, self._redo = self._redo, None
            if redo[:2] == (self._pc(), v): self.regs[FMC_CTL] = v & ~0x40; return
        if v & 0x03: self._flash_at = self.now_us
        if v & 0x80: self.fmc_unlocked = False; self._keys = []
        if not v & 0x40 or not v & 0x06 or self._cut_now: return
        mass = bool(v & 0x04)
        a = FLASH if mass else self.regs.get(FMC_ADDR, 0) & ~(PAGE - 1)
        if not mass and a < FSIZE: a += FLASH                                  # alias address
        if not self.fmc_unlocked: self.flash_errors.append(('erase-locked', a)); return
        if not FLASH <= a < FLASH + FSIZE: self.flash_errors.append(('erase-range', a)); return
        for page in (range(FLASH, FLASH + FSIZE, PAGE) if mass else (a,)):
            self._guard('erase', page, PAGE)
            old = bytes(self.mu.mem_read(page, PAGE))
            self.flash_writes.append(('erase', page, self.ms))
            self._flash_op('erase', page, old, b'\xff' * PAGE)
            if self._cut_now: return
        self.regs[FMC_CTL] = v & ~0x40
        if self.stall and not self._in_handler:   # stop here, so nothing runs before the time passes
            self._redo = (self._pc(), v, self._runs); self.mu.emu_stop()

    def _flash_wr(self, *a):                      # emu.py's hook: replaced by _wprot
        pass

    def _wprot(self, uc, access, addr, size, value, ud):
        if self._cut_now or not self.powered: return True
        if 0x1FFFF000 <= addr < 0x20000000:
            self.violations.append(('option-bytes', addr, self.ms, self._pc())); return True
        a = addr if addr >= FLASH else addr + FLASH
        if not FLASH <= a < FLASH + FSIZE: return False
        ctl = self.regs.get(FMC_CTL, 0)
        new = (value & ((1 << 8 * size) - 1)).to_bytes(size, 'little')
        old = bytes(uc.mem_read(a, size))
        self._guard('program', a, size)
        if not (self.fmc_unlocked and ctl & 1 and size in (2, 4) and not a % size and old == b'\xff' * size):
            self.flash_errors.append(('program', hex(a), size, hex(value), old.hex(), hex(ctl)))
            self.regs[FMC_STAT] = self.regs.get(FMC_STAT, 0) | PGERR
            return True
        self.flash_writes.append(('prog', a, value))
        self._flash_at = self.now_us
        self._flash_op('program', a, old, new)
        return True                               # handled: Unicorn skips the store itself

    # ================= running =================
    def _fault(self, uc, addr, size, ud):
        if addr in FACTORY_TRAPS and bytes(uc.mem_read(addr, 2)) == b'\xfe\xe7':
            self._trap = addr; uc.emu_stop()

    def _crash(self, reason, pc):
        self.hung = True
        self.crashes.append((self.ms, reason, pc))
        if self.on_crash == 'raise':
            raise Crash(f'{reason} at {pc:08x} (ms {self.ms})')

    def _exec(self, begin, until, count):
        """Run the CPU. False if it can't carry on (crash, reset, power cut)."""
        self._trap = None
        self._runs += 1
        err = None
        try:
            self.mu.emu_start(begin, until, count=count)
        except UcError as e:
            err = e
        if self._cut_now:
            self._cut_now = False; self.power_off(); return False
        if not self.powered: return False
        if self._reset_req:
            self._restart(self._reset_req); return False
        if until != MAGIC and self._pc() & ~1 == MAGIC:
            # Unicorn would otherwise stop there silently (it remembers its old exit point)
            self._crash('branched to unmapped memory', MAGIC); return False
        if self._trap is not None:
            self._crash('entered a fault handler', self._trap); return False
        if err:
            pc = self._pc()
            try: blank = bytes(self.mu.mem_read(pc & ~1, 2)) == b'\xff\xff'
            except UcError: blank = False
            self._crash('executed blank flash' if blank and pc < RAM else str(err), pc)
            return False
        return True

    def _systick(self):
        """Run the SysTick handler named by the current vector table."""
        mu = self.mu
        vtor = self.regs.get(VTOR, 0) & ~0x7F
        try: handler = struct.unpack('<I', mu.mem_read(vtor + 0x3C, 4))[0]
        except UcError: self._crash('vector table unreadable', vtor); return False
        saved = [mu.reg_read(r) for r in emu.REGS]
        pc = mu.reg_read(UC_ARM_REG_PC)
        mu.reg_write(UC_ARM_REG_SP, (saved[13] - 0x80) & ~7)
        mu.reg_write(UC_ARM_REG_LR, MAGIC | 1)
        if not handler & 1: self._crash('SysTick vector is not a Thumb address', handler); return False
        self._in_handler = True
        ok = self._exec(handler, MAGIC, 100000)
        self._in_handler = False
        if not ok: return False
        if mu.reg_read(UC_ARM_REG_PC) != MAGIC:
            self._crash('SysTick handler did not return', mu.reg_read(UC_ARM_REG_PC)); return False
        for r, v in zip(emu.REGS, saved): mu.reg_write(r, v)
        mu.reg_write(UC_ARM_REG_PC, pc | 1)
        self.pc = pc | 1
        return True

    def _step_out_of_it(self):
        mu = self.mu
        for _ in range(8):
            if not mu.reg_read(UC_ARM_REG_XPSR) & 0x0600FC00: return True
            if not self._exec(mu.reg_read(UC_ARM_REG_PC) | 1, 0xFFFFFFFF, 1): return False
            self.pc = mu.reg_read(UC_ARM_REG_PC) | 1
        return True

    def _unmasked(self):
        """At a ms boundary, as emu.py: leave IT blocks and wait (a bounded time) for cpsie."""
        mu = self.mu
        if not self._step_out_of_it(): return False
        for _ in range(30):
            if not mu.reg_read(UC_ARM_REG_PRIMASK) & 1: return True
            if not self._exec(mu.reg_read(UC_ARM_REG_PC) | 1, 0xFFFFFFFF, 1000): return False
            self.pc = mu.reg_read(UC_ARM_REG_PC) | 1
            if not self._step_out_of_it(): return False
        return True

    def _ms_boundary(self, cpu):
        live = cpu and self.powered and not self.hung
        if live: live = self._unmasked()
        for f in list(self.on_ms): f(self)
        if self.powered and self._irq_tick_on():
            if not live or self.mu.reg_read(UC_ARM_REG_PRIMASK) & 1:
                self.tick_pend = True             # several missed ticks leave one pending
            else:
                self.tick_acc += 1000.0 / self._tick_us()
                if self.tick_pend: self.tick_pend = False; self.tick_acc = max(self.tick_acc, 1.0)
                while self.tick_acc >= 1.0 - 1e-9:
                    self.tick_acc -= 1.0
                    if not (self._systick() and self._irq_tick_on()): break
        self.ms += 1
        if self.powered and self._wdg_end is not None and self.now_us >= self._wdg_end:
            self._restart('watchdog')

    def _advance(self, units, cpu):
        self.used += units
        self._deliver()
        if self.used >= Q - 1e-6:
            self.used = max(0, self.used - Q)
            if self.used < 1e-6: self.used = 0
            self._ms_boundary(cpu)

    def _room(self):
        """Instruction units until the next thing that must happen on time."""
        n = Q - self.used
        s = self.serial
        if s.qi < len(s.queue):
            n = min(n, max(30, math.ceil((s.queue[s.qi][0] - self.now_us) * KPU)))
        return n

    def run_ms(self, ms):
        end = self.ms + ms
        was_powered = self.powered
        while self.ms < end:
            if not self.powered or self.hung:
                self.stall = 0
                self._advance(self._room(), False)
                if was_powered and not self.powered: return False
            elif self.stall > 0:
                n = min(self.stall, self._room())
                self.stall -= n
                if self.stall < 1e-6: self.stall = 0
                self._advance(n, False)
                if not self.stall and self.tick_pend and self.powered and not self.hung \
                        and not self.mu.reg_read(UC_ARM_REG_PRIMASK) & 1 and self._step_out_of_it():
                    self.tick_pend = False
                    if self._irq_tick_on(): self._systick()
            else:
                n = int(math.ceil(self._room()))
                if self.regs.get(FMC_CTL, 0) & 3:     # PG/PER set: flash work is near, take short steps
                    n = min(n, 16 if self.now_us - self._flash_at < 200 else 200)
                c = self.regs.get(ST_CTL, 0)
                if c & 3 == 1:                    # polled SysTick: give the flag a chance to be seen
                    n = min(n, max(150, min(3000, int(self._tick_us() * KPU / 4))))
                before = len(self.resets)
                if self._exec(self.pc, 0xFFFFFFFF, n):
                    self.pc = self.mu.reg_read(UC_ARM_REG_PC) | 1
                    if self._redo:                    # an erase stopped the slice early
                        if self._redo[0] != self._pc(): self._redo = None    # it had completed (IT block)
                        n = 0
                    if n: self._advance(n, True)
                elif was_powered and not self.powered:
                    return False
                elif len(self.resets) != before:
                    self._advance(min(30, self._room()), False)   # a restart takes a moment
            if was_powered and not self.powered: return False
        return True

    def run_until(self, pred, max_ms):
        for _ in range(max_ms):
            if pred(): return True
            if not self.run_ms(1): break
        return bool(pred())

    def check(self):
        for name in ('violations', 'flash_errors', 'crashes', 'clock_errors'):
            v = getattr(self, name)
            assert not v, f'{name}: {v[:5]} ({len(v)} in all)'

def partial(kind, old, new, seed):
    """What an interrupted operation leaves behind; the same seed gives the same result.
    Erase: some 0 bits have become 1 (either a leading part of the page, or scattered bits).
    Program: some of the bits that should clear have cleared.  Unstable cells that read
    differently each time, which a real chip can leave, are NOT modelled."""
    rnd = random.Random(f'{seed}:{kind}:{old.hex()}:{new.hex()}')
    o = int.from_bytes(old, 'little'); n = int.from_bytes(new, 'little')
    if kind == 'erase':
        if seed % 2 == 0:
            k = rnd.randrange(1, len(old))
            return new[:k] + old[k:]
        p = rnd.uniform(0.05, 0.95)
        return bytes(b | sum(1 << i for i in range(8) if rnd.random() < p) for b in old)
    bits = [i for i in range(len(old) * 8) if (o & ~n) >> i & 1]
    if len(bits) > 1:
        for i in rnd.sample(bits, rnd.randrange(1, len(bits))): o &= ~(1 << i)
    elif bits and rnd.random() < 0.5:
        o &= ~(1 << bits[0])
    return o.to_bytes(len(old), 'little')

class Board(harness.Board):
    """harness.Board on this emulator. Thermistor readings go wherever the running code pointed
    ADC DMA (DMA0 channel 0), and only while that channel is on."""
    def __init__(self, image, tL=25.0, tR=25.0, rhL=40, rhR=40, heat=28, **kw):
        d = self.d = Dryer(image, **kw)
        self.tbl = None; self.codes = {}
        self.heatL = self.heatR = heat
        d.sensL.temp_c, d.sensR.temp_c, d.sensL.rh, d.sensR.rh = tL, tR, rhL, rhR
        d.run_ms(20)
        d.on_ms = [self._adc] + list(getattr(self, 'extra', []))
        t = ntc.table(d)
        if self._valid(t): self.tbl = t
    @staticmethod
    def _valid(t):
        return all(a > b for a, b in zip(t, t[1:])) and t[-1] > 0 and t[0] < 10000000
    def _adc(self, d):
        if d.ms % 10 or not d.powered or not d.regs.get(0x40020008, 0) & 1: return
        a = d.regs.get(0x40020014, 0)
        if not RAM <= a <= RAM + d.ram_size - 120: return
        if self.tbl is None:
            t = ntc.table(d)
            if not self._valid(t): return
            self.tbl = t
        x, y = self._code(self.heatL), self._code(self.heatR)
        d.mu.mem_write(a, struct.pack('<30I', *([x, y] * 15)))
