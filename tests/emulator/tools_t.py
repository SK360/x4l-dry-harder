# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Shared helpers for the on-screen calibration tests."""
import struct
import oscal_build as ob
INV = {0xFA: '0', 0x60: '1', 0xD6: '2', 0xF4: '3', 0x6C: '4', 0xBC: '5', 0xBE: '6', 0xE0: '7', 0xFE: '8', 0xFC: '9',
       0x9A: 'C', 0xEE: 'A', 0x1A: 'L', 0x06: 'r', 0x9E: 'E', 0x00: ' ', 0x04: '-', 0xCE: 'P'}
def ch(b): return INV.get(b & 0xFE, '?')
def name_field(lcd): return ''.join(ch(b) for b in lcd[14:20])
def temp_field(lcd):
    s = ch(lcd[11]) + ch(lcd[12])
    return int(s) if s.isdigit() else s
def cs(d):
    m = d.mu.mem_read(ob.CS, 0x40)
    return dict(magic=struct.unpack('<I', m[0:4])[0], state=m[4], setcnt=m[5], ch=m[6], dirty=m[7],
                timer=struct.unpack('<H', m[8:10])[0], k=struct.unpack('<f', m[12:16])[0], lock=m[16], msg=m[17],
                S=struct.unpack('<2f', m[0x18:0x20]), Tnok=struct.unpack('<2f', m[0x20:0x28]))
def parse_rec(raw):
    magic, n0, n1, ver = struct.unpack('<I3B', raw[:7])
    pts = []
    for c, n in ((0, n0), (1, n1)):
        base = 8 + ob.STRIDE * c
        pts.append([struct.unpack('<2f', raw[base + 8 * i: base + 8 * i + 8]) for i in range(min(n, ob.MAXPTS))])
    crc = struct.unpack('<I', raw[ob.REC_LEN - 4:ob.REC_LEN])[0]
    return dict(magic=magic, n=(n0, n1), ver=ver, pts=pts, crc=crc)
def ram_rec(d): return parse_rec(bytes(d.mu.mem_read(ob.REC, ob.REC_LEN)))
def flash_rec(img): return parse_rec(img[ob.REC_FL - 0x08000000: ob.REC_FL - 0x08000000 + ob.REC_LEN])
def crc32_fw(data):
    c = 0xFFFFFFFF
    for b in data:
        c ^= b << 24
        for _ in range(8): c = ((c << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if c & 0x80000000 else (c << 1) & 0xFFFFFFFF
    return c
def flash_rec_valid(img):
    o = ob.REC_FL - 0x08000000; raw = img[o:o + ob.REC_LEN]
    r = parse_rec(raw)
    return r['magic'] == ob.REC_MAGIC and crc32_fw(raw[:ob.REC_LEN - 4]) == r['crc'] and max(r['n']) <= ob.MAXPTS
def interp(pts, S):
    if not pts: return 0.0
    if S <= pts[0][0]: return pts[0][1]
    for (s0, d0), (s1, d1) in zip(pts, pts[1:]):
        if S < s1: return d0 + (S - s0) * (d1 - d0) / (s1 - s0)
    return pts[-1][1]
def fwT(d, chn):
    p = d.u32(0x2000013C + 4 * chn); return d.f32(p + 0x2C)
