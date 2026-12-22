# X4L: Dry Harder - MIT license (see LICENSE)
"""The heater limit's arithmetic in plain Python, to read or to port from. The dryer runs the assembly in
firmware/dryer_control.py; test_model.py checks that both give the same numbers.

Temperatures are whole numbers in 0.1 C, power is 0 to 800 (800 = 100 %). Division rounds toward zero,
except where >> is used."""

def div(a, b): return int(a / b)
def clamp(v, low, high): return max(low, min(high, v))

def limit_from_line(line, air, cap=0, offset=20):
    """The limit in force. line: learned cutoff at 100 C air. air: as displayed, -1 if missing.
    cap: a fixed limit set by hand, 0 = none."""
    air = clamp(air, 850, 1000)
    margin = div((1000 - air) * 2, 15)                       # 2.0 C at 85 C air, 0 at 100 C
    target = line - ((1000 - air) >> 2) - margin
    limit = target + offset
    return min(limit, cap) if cap else limit

def line_from_cutout(peak, air):
    """The line to save after a cutout. peak: the heater's highest reading. air: at that moment."""
    gap = div(20 * clamp(air - 850, 0, 150), 150)            # 0 at 85 C air, 2.0 C at 100 C
    return max(1100, peak + ((1000 - air) >> 2) - gap)

class Limiter:
    """One heater. Call second() once a second, output() whenever power is set."""
    def __init__(self, offset=20, gain=2, integral=60, lead=5, start=20):
        self.offset, self.gain, self.integral, self.lead, self.start = offset, gain, integral, lead, start
        self.history = None              # the last 5 readings, one a second
        self.predicted = None
        self.near = False                # controlling, or leaving full power alone
        self.i = 800 * 64                # integral, in 1/64 of a power step
        self.ceiling = 800
        self.lowest_backstop = 800       # that held power below the ceiling in the last second

    def second(self, heater, request, limit):
        self.history = (self.history or [heater] * 5)[1:] + [heater]
        self.predicted = heater + div((heater - self.history[0]) * self.lead, 4)
        error = limit - self.offset - self.predicted
        if error > (300 if self.near else 80):               # enter within 8 C of the aim, leave at 30 C
            self.near, self.i, self.ceiling = False, 800 * 64, 800
        else:
            if not self.near:
                self.near, self.i = True, min(self.i, self.start * 8 * 64)
            step = div(error * self.gain * 256, 5 * self.integral)
            if step <= 0 or request > self.ceiling:          # don't wind up while the ceiling isn't in use
                self.i += step
            self.i = clamp(min(self.i, self.lowest_backstop * 64), 0, 800 * 64)
            self.ceiling = clamp((self.i >> 6) + div(error * self.gain * 4, 5), 0, 800)
        self.lowest_backstop = 800

    def output(self, heater, request, limit):
        """Power to send to the heater. request (the firmware's own value) is never changed."""
        room = limit - max(heater, self.predicted)
        backstop = 0 if room <= 0 else room * 25 if room < 32 else 800
        if request > backstop and backstop < self.ceiling:
            self.lowest_backstop = min(self.lowest_backstop, backstop)
        return min(request, backstop, self.ceiling)
