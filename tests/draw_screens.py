# X4L: Dry Harder - MIT license (see LICENSE)
"""python draw_screens.py [calibrate limit_menu always_on hottest]       Needs DRYER_BACKUP (see docs/developing.md). Draws docs/images/screens/*.svg.

Runs the firmware in the emulator, presses the keys a person would, and draws exactly the segments it sends
to the screen. Only the drawing around them (ring, labels, keys) is ours, laid out like the real panel."""
import math, multiprocessing, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build
from harness import Board
OUT = os.path.join(HERE, '..', 'docs', 'images', 'screens')

# ------------------------------------------------------------------ drawing
W, H = 440, 322
ON, DIM, GREEN = '#f4f7f6', '#1d2222', '#6cc04a'
SEGS = (('a', 0x80), ('b', 0x40), ('c', 0x20), ('d', 0x10), ('f', 0x08), ('g', 0x04), ('e', 0x02))

def digit(x, y, w, h, t):
    """Seven segment outlines: name -> svg points."""
    s, m, g = t / 2, h / 2, t * .14
    def bar(y0): return [(x+s+g, y0), (x+t+g, y0-s), (x+w-t-g, y0-s), (x+w-s-g, y0), (x+w-t-g, y0+s), (x+t+g, y0+s)]
    def post(x0, a, b): return [(x0, a+g), (x0+s, a+s+g), (x0+s, b-s-g), (x0, b-g), (x0-s, b-s-g), (x0-s, a+s+g)]
    top, mid, low = y + s, y + m, y + h - s
    r = dict(a=bar(top), g=bar(mid), d=bar(low), f=post(x+s, top, mid), b=post(x+w-s, top, mid),
             e=post(x+s, mid, low), c=post(x+w-s, mid, low))
    return {k: ' '.join(f'{a:.1f},{b:.1f}' for a, b in v) for k, v in r.items()}

def time_glyph(f, i): return (f[2+i] >> 4 | (f[3+i] & 0x0F) << 4) & 0xFE

def segments(f):
    """[(svg points, lit)] for every segment on the panel, from the 20 bytes the firmware sends."""
    out = []
    def put(byte, x, y, w, h, t):
        for k, p in digit(x, y, w, h, t).items(): out.append((p, bool(byte & dict(SEGS)[k])))
    def one(lit, x, y, h, t):
        d = digit(x, y, 0, h, t); out.extend(((d['b'], lit), (d['c'], lit)))
    one(f[0] & 1, 45, 127, 31, 5); put(f[0], 51, 127, 18, 31, 5); put(f[1], 73, 127, 18, 31, 5)          # setting
    one(f[11] & 1, 171, 80, 56, 8); put(f[11], 181, 80, 32, 56, 8); put(f[12], 219, 80, 32, 56, 8)       # chamber (PV)
    put(f[9], 204, 175, 15, 25, 3.6); put(f[10], 222, 175, 15, 25, 3.6)                                  # humidity
    for i in range(6):                                                                                   # time
        put(time_glyph(f, i), 15 + i * 25 + i // 2 * 8, 201, 20, 37, 5)
    for i in range(6): put(f[14+i], 276 + i * 26, 201, 20, 37, 5)                                        # material
    return out

def dots(f):
    for lit, x in ((f[4] & 0x10, 64), (f[6] & 0x10, 122)):
        for y in (213, 226): yield f'<rect x="{x}" y="{y}" width="4" height="4"/>', bool(lit)

def svg(title, a, b=None, keys=()):
    """One screen. b: the other half of a blink. keys: the keys to press, drawn in green."""
    def lit(f): return [(f'<polygon points="{p}"/>', on) for p, on in segments(f)] + list(dots(f))
    A, B = lit(a), lit(b or a)
    same = ''.join(s for (s, x), (_, y) in zip(A, B) if x and y); off = ''.join(s for (s, x), (_, y) in zip(A, B) if not x and not y)
    only_a = ''.join(s for (s, x), (_, y) in zip(A, B) if x and not y); only_b = ''.join(s for (s, x), (_, y) in zip(A, B) if y and not x)
    t = lambda x, y, size, s, c=ON, extra='': f'<text x="{x}" y="{y}" font-size="{size}" fill="{c}"{extra}>{s}</text>'
    ring = ''
    for k in range(7):
        m = math.radians(-90 + k * 45.5 if k < 4 else -90 - (k - 3) * 45.5); h = math.radians(18.5); R, cx, cy = 84, 221, 109
        p = lambda q: f'{cx + R * math.cos(q):.1f} {cy + R * math.sin(q):.1f}'
        ring += f'<path d="M{p(m-h)}A{R} {R} 0 0 1 {p(m+h)}"/>'
    left, right = a[2] & 0x08, a[13] & 0x40
    auto_on, auto_off = a[16] & 1, a[18] & 1
    box = ''
    gear = ''.join(f'<rect x="-3.4" y="-16" width="6.8" height="8" rx="1.5" transform="rotate({k*45})"/>' for k in range(8))
    gear = f'<g transform="translate(53 283)">{gear}<path fill-rule="evenodd" d="M-11 0a11 11 0 1 0 22 0a11 11 0 1 0-22 0M-5 0a5 5 0 1 0 10 0a5 5 0 1 0-10 0"/></g>'
    marks = dict(gear=gear, up='<path d="M149 296h30l-15-26z"/>', down='<path d="M261 270h30l-15 26z"/>',
                 lr='<text x="387" y="293" font-size="27" text-anchor="middle">L/R</text>')
    for i, k in enumerate(('gear', 'up', 'down', 'lr')):
        hot = k in keys; x = 7 + i * 111
        box += (f'<rect x="{x}" y="254" width="93" height="58" rx="3" fill="{"#17330f" if hot else "none"}" stroke="{GREEN if hot else "#c9cfcd"}" '
                f'stroke-width="{3 if hot else 1}"/><g fill="{GREEN if hot else ON}">{marks[k]}</g>')
    style = ''
    if only_a or only_b:
        style = ('<style>.a{animation:k 1.4s steps(1) infinite}.b{animation:k 1.4s steps(1) -.7s infinite;opacity:0}'
                 '@keyframes k{0%{opacity:1}50%{opacity:0}}@media(prefers-reduced-motion:reduce){.a,.b{animation:none}}</style>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" font-family="Helvetica,Arial,sans-serif">'
            f'<title>{title}</title>{style}<rect width="{W}" height="{H}" rx="6" fill="#030605"/>'
            f'<g fill="none" stroke="{ON}" stroke-width="9">{ring}</g>'
            + t(94, 49, 34, 'L', ON if left else '#2b3131') + t(326, 49, 34, 'R', ON if right else '#2b3131')
            + t(221, 58, 17, 'PV', ON, ' text-anchor="middle"') + t(255, 136, 25, '°C') + t(94, 158, 15, '°C')
            + t(241, 184, 9, '%') + t(241, 197, 10, 'RH') + t(16, 190, 16, 'Time') + t(430, 190, 16, 'Material', ON, ' text-anchor="end"')
            + t(369, 142, 13, 'ON', ON if auto_on else '#2b3131') + t(369, 158, 13, 'OFF', ON if auto_off else '#2b3131')
            + f'<rect x="401" y="129" width="26" height="29" rx="3" fill="{GREEN}"/>' + t(414, 141, 10.5, 'AU', '#030605', ' text-anchor="middle" font-weight="bold"')
            + t(414, 154, 10.5, 'TO', '#030605', ' text-anchor="middle" font-weight="bold"')
            + f'<g fill="none" stroke="{GREEN}" stroke-width="2"><path d="M24 145v-13a3 3 0 0 1 6 0v13a6 6 0 1 1-6 0z"/><path d="M194 178c4 5 6 8 6 11a6 6 0 0 1-12 0c0-3 2-6 6-11z"/></g>'
            f'<g fill="{DIM}">{off}{only_a}{only_b}</g><g fill="{ON}">{same}</g><g class="a" fill="{ON}">{only_a}</g><g class="b" fill="{ON}">{only_b}</g>{box}</svg>\n')

# ------------------------------------------------------------------ the firmware, and a person at the keys
class Person:
    def __init__(self, sensor, humidity, build_name='full'):
        self.b = Board(build.image(build_name), sensor, 24, humidity, 40); self.b.run(9000)
    def tap(self, key, n=1):
        for _ in range(n): self.b.press(key, hold=100, gap=250)
    def hold(self, *keys, ms): self.b.d.keys.held = set(keys); self.b.run(ms); self.b.d.keys.held = set(); self.b.run(200)
    def wait(self, ms): self.b.run(ms)
    def see(self, want=None):
        """(frame, other half of a blink or None). want: a test for the half to show first. The ring's
        running animation and the seconds are held still."""
        seen = []
        for _ in range(16):
            self.b.run(100); f = bytearray(self.b.lcd); f[8] = f[8] & 0x0F | 0xF0; f[13] |= 0xBB
            if seen: f[7], f[8] = (seen[0][7], seen[0][8]) if (f[2:7] == seen[0][2:7]) else (f[7], f[8])
            if f not in seen: seen.append(f)
        if want: seen.sort(key=lambda f: not want(f))
        return seen[0], next((f for f in seen[1:] if f[14:] != seen[0][14:] or f[3:7] != seen[0][3:7]), None)

name = lambda text: (lambda f: ''.join({0x9A: 'C', 0xEE: 'A', 0x1A: 'L', 0x9E: 'E', 0x06: 'r', 0x26: 'n', 0x6E: 'H', 0x16: 'c'}.get(x & 0xFE, ' ') for x in f[14:19]).startswith(text))

def calibrate():
    p = Person(55.4, 12); p.tap('set', 3); p.tap('down'); p.wait(16000)              # PETG, 65 C
    p.tap('set'); p.tap('down', 5); p.wait(16000)                                    # down to 60 C
    p.hold('chamber', ms=1300); p.wait(6000)
    yield 'calibrate-1', 'Left chamber steady at 60 °C', p.see()[0], None, ()
    p.hold('up', 'down', ms=2000)
    yield 'calibrate-2', 'CAL blinks', *p.see(name('CAL')), ('up', 'down')
    p.tap('set', 2)
    yield 'calibrate-3', 'CAL L: calibrating the left chamber, showing 60 °C', *p.see(), ('gear',)
    p.tap('up', 3)
    yield 'calibrate-4', 'Raised to 63 °C to match the thermometer', *p.see(), ('up',)
    p.tap('set')
    yield 'calibrate-5', 'Saved, back to the normal screen', p.see()[0], None, ('gear',)

def limit_menu():
    p = Person(24, 30); p.hold('up', 'down', ms=2000); p.tap('set', 3)
    for i, text in enumerate(('learn', 'check', 'clear')):
        if i: p.tap('down')
        yield 'limit-' + text, f'Heater limit menu: {text}', *p.see(), ('gear',) if not i else ('up', 'down')

dashes = lambda f: time_glyph(f, 0) == time_glyph(f, 1) == 0x04          # --:On:--

def always_on():
    p = Person(43, 14); p.tap('set', 3); p.tap('up', 1); p.wait(16000); p.tap('set', 2); p.tap('down', 17)         # 8 h down past 0
    f, g = p.see(dashes); assert dashes(f), 'Always On not reached'
    yield 'always-on', 'Always On: the time shows --:On:--', f, g, ('down',)

def hottest(which):
    p = Person(73.0 if which == 'factory' else 91.4, 8, which); p.tap('set'); p.tap('up', 27 if which == 'full' else 2); p.wait(16000)
    yield ('stock-maximum', 'Stock firmware at its highest setting, 75 °C') if which == 'factory' else ('new-maximum', 'This firmware at its highest setting, 100 °C'), None, p.see()[0], None, ('up',)

def job(j):
    fn, a = j; made = []
    for item in fn(*a):
        if isinstance(item[0], tuple): item = (*item[0], *item[2:])
        fname, title, f, g, keys = item
        with open(os.path.join(OUT, fname + '.svg'), 'w', encoding='utf8') as o: o.write(svg(title, f, g, keys))
        made.append((fname, bytes(f).hex(' ')))
    return made

if __name__ == '__main__':
    os.makedirs(OUT, exist_ok=True)
    jobs = [(calibrate, ()), (limit_menu, ()), (always_on, ()), (hottest, ('factory',)), (hottest, ('full',))]
    jobs = [j for j in jobs if not sys.argv[1:] or j[0].__name__ in sys.argv[1:]]
    with multiprocessing.Pool(3) as pool:
        for made in pool.imap(job, jobs):
            for m in made: print(*m)
