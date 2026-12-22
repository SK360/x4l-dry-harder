# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Simple thermal model of the two chambers, driven by the firmware's heater PWM (TIMER0 CH1/CH2).
Time constants are shortened ~5x so closed-loop tests settle in a few emulated minutes."""
class Chamber:
    def __init__(self, a=1.0, b=0.0, amb=24.0):
        self.a, self.b = a, b                 # sensor bias: real = a*S + b  (S = factory reading)
        self.amb = amb; self.air = amb; self.heater = amb; self.sens = amb; self.duty = 0.0
        self.max_air = amb
    def step(self, dt):
        Kh, Bh, Ka, La, tau = 30.0, 0.25, 0.0215, 0.010, 8.0
        self.heater += dt * (Kh * self.duty - Bh * (self.heater - self.air))
        self.air += dt * (Ka * (self.heater - self.air) - La * (self.air - self.amb))
        self.sens += dt * (self.air - self.sens) / tau
        self.max_air = max(self.max_air, self.air)
    def reading(self):                        # what the AHT30 reports (factory scale)
        return (self.sens - self.b) / self.a

class Plant:
    def __init__(self, board, biasL=(1.0, 0.0), biasR=(1.0, 0.0)):
        self.b = board; self.L = Chamber(*biasL); self.R = Chamber(*biasR)
        board.d.on_ms.append(self.tick)
    def tick(self, d):
        if d.ms % 100: return
        car = d.regs.get(0x40012C2C, 799) + 1
        self.L.duty = min(1.0, d.regs.get(0x40012C38, 0) / car)
        self.R.duty = min(1.0, d.regs.get(0x40012C3C, 0) / car)
        for c in (self.L, self.R): c.step(0.1)
        d.sensL.temp_c = self.L.reading(); d.sensR.temp_c = self.R.reading()
        self.b.heatL = self.L.heater; self.b.heatR = self.R.heater
