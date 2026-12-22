# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Whole-firmware emulator for the Space Pi X4 Lite control board (GD32F303CB).
Polled firmware + SysTick: SysTick is injected every TICK_INSNS instructions."""
import struct, collections
from unicorn import *
from unicorn.arm_const import *

MAGIC = 0x0801FFF0            # return trampoline for injected SysTick (inside flash, never executed for real)
REGS = [UC_ARM_REG_R0+i for i in range(13)] + [UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_XPSR] + \
       [UC_ARM_REG_S0+i for i in range(32)] + [UC_ARM_REG_FPSCR]

class Dryer:
    TICK_BYTES = 6000          # ~2400 instructions of firmware per emulated millisecond

    def __init__(self, image, trace=False):
        self.fw = bytes(image)
        mu = self.mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        mu.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M4)
        mu.mem_map(0x08000000, 0x20000); mu.mem_write(0x08000000, self.fw)
        mu.mem_map(0x0, 0x20000); mu.mem_write(0, self.fw)
        mu.mem_map(0x20000000, 0x10000)
        mu.mem_map(0x1FFFF000, 0x1000)
        self.regs = {}
        self.acc = collections.Counter()
        self.periph_read = {}      # addr -> fn(value)->value
        self.periph_write = {}     # addr -> fn(value)
        mu.mmio_map(0x40000000, 0x30000, self._r, None, self._w, None)
        mu.mmio_map(0xE0000000, 0x100000, self._sr, None, self._sw, None)
        self.flash_writes = []; self.flash_errors = []
        mu.mem_write(0x1FFFF7E0, struct.pack('<H', 128))          # flash size field (KB)
        self.fmc_unlocked = False; self.regs[0x40022010] = 0x80
        self.periph_write[0x40022004] = self._fmc_key
        self.periph_write[0x40022010] = self._fmc_ctl
        mu.hook_add(UC_HOOK_MEM_WRITE, self._flash_wr, begin=0x08000000, end=0x0801FFFF)
        mu.hook_add(UC_HOOK_MEM_WRITE, self._flash_wr, begin=0x00000000, end=0x0001FFFF)
        self.faults = []
        for a in (0x0800025A, 0x0800142C, 0x080010C4, 0x08001170, 0x08002604, 0x08002606, 0x080035D0):
            mu.hook_add(UC_HOOK_CODE, self._fault, begin=a, end=a)
        sp, rst = struct.unpack('<II', self.fw[:8])
        mu.reg_write(UC_ARM_REG_SP, sp)
        self.pc = rst | 1
        self.ms = 0
        self.budget = 0
        self.tick_due = False
        self.systick = struct.unpack('<I', self.fw[0x3C:0x40])[0]
        self.trace = trace
        self.code_hooks = []

    # ---------------- peripherals ----------------
    def _rd(self, a, size):
        v = self.regs.get(a, 0)
        if a == 0x40021000: v |= (1 << 1) | (1 << 17) | (1 << 25)   # RCC ready flags
        if a == 0x40021004: v = (v & ~0xC) | ((v & 3) << 2)          # SCSS follows SCS
        if a == 0x40007004: v |= 0x30000                              # PMU high-driver ready
        if a == 0x40012408: v &= ~0xC                                 # ADC calibration done at once
        if a == 0x40012400: v |= 0x2                                  # ADC end of conversion
        if a == 0x40013800: v |= 0xC0                                 # USART0 TX empty/complete
        f = self.periph_read.get(a)
        if f: v = f(v)
        return v
    def _r(self, uc, off, size, ud):
        a = 0x40000000 + off; self.acc[('R', a)] += 1; return self._rd(a, size)
    def _w(self, uc, off, size, val, ud):
        a = 0x40000000 + off; self.acc[('W', a)] += 1; self.regs[a] = val
        f = self.periph_write.get(a)
        if f: f(val)
    def _sr(self, uc, off, size, ud):
        a = 0xE0000000 + off; self.acc[('R', a)] += 1
        v = self.regs.get(a, 0)
        if a == 0xE000E010: v |= 1 << 16
        return v
    def _sw(self, uc, off, size, val, ud):
        a = 0xE0000000 + off; self.acc[('W', a)] += 1; self.regs[a] = val

    # ---------------- flash controller (FMC) ----------------
    def _fmc_key(self, v):
        self._keys = (getattr(self, '_keys', []) + [v])[-2:]
        if self._keys == [0x45670123, 0xCDEF89AB]: self.fmc_unlocked = True; self.regs[0x40022010] &= ~0x80
    def _fmc_ctl(self, v):
        if v & 0x80: self.fmc_unlocked = False
        if (v & 0x42) == 0x42:                       # PER + START: erase the page in FMC_ADDR
            a = self.regs.get(0x40022014, 0) & ~0x7FF
            if not self.fmc_unlocked: self.flash_errors.append(('erase-locked', a)); return
            off = a - 0x08000000
            if not (0 <= off < 0x20000): self.flash_errors.append(('erase-range', a)); return
            self.mu.mem_write(0x08000000 + off, b'\xff' * 0x800); self.mu.mem_write(off, b'\xff' * 0x800)
            self.flash_writes.append(('erase', a, self.ms))
            self.regs[0x40022010] = v & ~0x40          # hardware clears START when the erase completes
    def _flash_wr(self, uc, access, addr, size, value, ud):
        a = addr if addr >= 0x08000000 else addr + 0x08000000
        ctl = self.regs.get(0x40022010, 0)
        old = int.from_bytes(uc.mem_read(a, size), 'little')
        ok = self.fmc_unlocked and (ctl & 1) and size == 4 and (old == 0xFFFFFFFF)
        if not ok: self.flash_errors.append(('program', hex(a), size, hex(value), hex(old), hex(ctl)))
        self.flash_writes.append(('prog', a, value))
        other = addr - 0x08000000 if addr >= 0x08000000 else addr + 0x08000000
        uc.mem_write(other, (value & ((1 << (8 * size)) - 1)).to_bytes(size, 'little'))
    def _fault(self, uc, addr, size, ud):
        self.faults.append(addr); uc.emu_stop()
        raise RuntimeError(f"firmware entered fault handler at {addr:08x}")
    def flash_image(self):
        return bytes(self.mu.mem_read(0x08000000, 0x20000))

    # ---------------- time ----------------
    def _blk(self, uc, addr, size, ud):
        if addr == MAGIC: return
        self.budget += size
        if self.budget >= self.TICK_BYTES and not self.in_tick:
            self.budget = 0
            self.tick_due = True
            uc.emu_stop()
    in_tick = False
    def _systick(self):
        mu = self.mu
        saved = [mu.reg_read(r) for r in REGS]
        pc = mu.reg_read(UC_ARM_REG_PC)
        sp = (saved[13] - 0x80) & ~7
        mu.reg_write(UC_ARM_REG_SP, sp)
        mu.reg_write(UC_ARM_REG_LR, MAGIC | 1)
        self.in_tick = True
        mu.emu_start(self.systick, MAGIC, count=5000)
        self.in_tick = False
        assert mu.reg_read(UC_ARM_REG_PC) == MAGIC, hex(mu.reg_read(UC_ARM_REG_PC))
        for r, v in zip(REGS, saved): mu.reg_write(r, v)
        self.ms += 1
        return pc

    INSNS_PER_MS = 30000
    def run_ms(self, ms):
        end = self.ms + ms
        mu = self.mu
        while self.ms < end:
            mu.emu_start(self.pc, 0xFFFFFFFF, count=self.INSNS_PER_MS)
            # never interrupt inside an IT block
            n = 0
            while mu.reg_read(UC_ARM_REG_XPSR) & 0x0600FC00:
                mu.emu_start(mu.reg_read(UC_ARM_REG_PC) | 1, 0xFFFFFFFF, count=1); n += 1
                assert n < 8
            # interrupts masked (cpsid i): let the firmware run on until it unmasks
            n = 0
            while mu.reg_read(UC_ARM_REG_PRIMASK) & 1:
                mu.emu_start(mu.reg_read(UC_ARM_REG_PC) | 1, 0xFFFFFFFF, count=1000); n += 1
                assert n < 2000, 'interrupts masked for too long'
                while mu.reg_read(UC_ARM_REG_XPSR) & 0x0600FC00:
                    mu.emu_start(mu.reg_read(UC_ARM_REG_PC) | 1, 0xFFFFFFFF, count=1)
            for f in self.on_ms: f(self)
            self.pc = self._systick() | 1
    on_ms = []

    def hook(self, kind, fn, begin=1, end=0):
        h = self.mu.hook_add(kind, fn, begin=begin, end=end); self.mu.ctl_flush_tb(); return h
    def at(self, addr, fn):
        """Call fn(dryer) whenever execution reaches addr."""
        return self.hook(UC_HOOK_CODE, lambda uc, a, s, u: fn(self), addr, addr)

    def u8(self, a): return self.mu.mem_read(a, 1)[0]
    def u16(self, a): return struct.unpack('<H', self.mu.mem_read(a, 2))[0]
    def u32(self, a): return struct.unpack('<I', self.mu.mem_read(a, 4))[0]
    def f32(self, a): return struct.unpack('<f', self.mu.mem_read(a, 4))[0]
