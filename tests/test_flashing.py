# X4L: Dry Harder - MIT license (see LICENSE)
"""python test_flashing.py       Needs DFK_FACTORY (see docs/developing.md). The flashing tool keeps the dryer's
learned heater lines, on-screen points and settings (no dryer needed: the ST-Link session is replaced)."""
import contextlib, io, os, re, struct, sys, types
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build
import fauxpi, mkimg, oscal, setmax, dryer_control as uc
load = lambda name, maxc=100: bytearray(build.image(name, maxc))
OFF, END = 0x1E800, 0x1F000
SET = 0x1F800
SEEN = {}                                   # last write: dryer reads, printed text
def write(image, dryer, tmp):
    """Run 'write' on a pretend dryer; returns its flash afterwards."""
    chip = {'f': bytes(dryer)}
    SEEN['reads'] = 0
    def session(cmds, done, what, **k):
        SEEN['reads'] += cmds[0].startswith('savemem')
        for c in cmds:
            q = re.search(r'"(.*?)"', c)
            if c.startswith('savemem'): open(q.group(1), 'wb').write(chip['f'])
            if c.startswith('load'): chip['f'] = open(q.group(1), 'rb').read()
        return done()
    fauxpi.session = session; open(tmp, 'wb').write(image)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert fauxpi.cmd_write(types.SimpleNamespace(image=tmp, calibrate=None, yes=True)) == 0
    SEEN['text'] = out.getvalue()
    return chip['f']
def run(tmp):
    new = load('full'); old = load('learned')
    rec = uc.hl4_record((1225, 1280), (1, 5), (4, 2), (0, 0)); dryer = bytearray(old); dryer[OFF:OFF + len(rec)] = rec
    r = write(new, dryer, tmp)
    assert r[OFF:END] == dryer[OFF:END] and r[:OFF] == new[:OFF] and r[END:] == new[END:], "lines not kept, or something else changed"
    bad = bytearray(dryer); bad[OFF + 5] ^= 1
    assert write(new, bad, tmp) == bytes(new), "a damaged record was kept"
    assert write(new, old, tmp) == bytes(new), "blank page"
    hl3 = load('limit'); assert write(hl3, dryer, tmp) == bytes(hl3), "lines written into an image that can't use them"
    assert 'will be ERASED' in SEEN['text'], "no warning that a plain image erases the learned lines"
    own = bytearray(new); own[OFF:OFF + 20] = uc.hl4_record((1200, 0)); assert write(own, dryer, tmp) == bytes(own), "the image's own lines were lost"
    fac = load('factory'); assert write(fac, dryer, tmp) == bytes(fac), "factory restore changed"
    print('oscal image:', oscal.is_patched(new)); print('PASS flashkeep')
def record(unit, left, right):
    """A valid settings record: non-default auto-start, humidity, preset and time."""
    d = bytes((unit, 1, 35, left, 7, 9, 0, 45, right, 3, 12, 0))
    return d + struct.pack('<I', fauxpi.firmware_crc(d))
def with_settings(flash, rec):
    f = bytearray(flash); f[SET:] = b'\xff' * (len(f) - SET); f[SET:SET + len(rec)] = rec; return f
def settings(tmp):
    plain90, plain100, os90 = bytearray(mkimg.kit_percal()), bytearray(mkimg.kit_percal()), load('onscreen', 90)
    setmax.apply(plain100, 100)
    os100 = load('onscreen')
    assert not any(oscal.is_patched(i) or fauxpi.LEARN_TAG in i for i in (plain90, plain100))
    hl4, fac = load('learned'), load('factory')
    real = with_settings(load('onscreen'), record(0, 100, 40))   # a dryer in use: left 100 C, right 40 C
    for f in (fac, real):                                   # the CRC is the firmware's own
        assert fauxpi.firmware_crc(f[SET:SET + 12]) == struct.unpack('<I', f[SET + 12:SET + 16])[0]
    def kept(image, dryer):
        r = write(image, dryer, tmp)
        assert SEEN['reads'] == 1, SEEN
        # on-screen images may also take the dryer's (blank) points page: compare outside it
        assert r[SET:] == dryer[SET:], "settings not kept"
        assert r[:END] == image[:END] and r[END + 0x800:SET] == image[END + 0x800:SET], "something else changed"
        if not oscal.is_patched(image): assert r[:SET] == image[:SET], "something else changed"
        assert "Keeping the dryer's settings" in SEEN['text'], SEEN
    def not_kept(image, dryer, why):
        assert write(image, dryer, tmp)[SET:] == image[SET:], "image's settings changed"
        if not oscal.is_patched(image): assert write(image, dryer, tmp) == bytes(image), "image changed"
        assert why in SEEN['text'], SEEN
    # 1: every kind of kit image keeps them, C and F, with or without on-screen / learned builds
    for image in (plain100, os100, hl4):
        assert image[SET:] != real[SET:]
        kept(image, real)
    for image in (plain90, os90, plain100, os100, hl4):
        kept(image, with_settings(fac, record(0, 90, 45)))
        kept(image, with_settings(fac, record(1, 185, 104)))
    kept(plain100, with_settings(fac, record(1, 203, 104)))
    # 2: blank page, or one bit wrong in the data or in the CRC
    good = with_settings(fac, record(0, 60, 55))
    not_kept(plain90, with_settings(fac, b''), 'No valid settings')
    for at in (SET, SET + 3, SET + 11, SET + 12, SET + 15):
        bad = bytearray(good); bad[at] ^= 1
        not_kept(plain90, bad, 'No valid settings')
    # 3: factory restore is byte exact and doesn't even read the dryer
    assert write(fac, good, tmp) == bytes(fac) and SEEN['reads'] == 0, "factory restore changed"
    named = os.path.join(os.path.dirname(tmp), 'MY_FACTORY_BACKUP.bin')    # even an odd one with a raised maximum
    assert write(plain100, good, named) == bytes(plain100) and SEEN['reads'] == 0, "backup file changed"
    # 4: a temperature the image doesn't allow, or an unknown maximum
    not_kept(plain90, real, '100 C is above')
    not_kept(plain90, with_settings(fac, record(0, 50, 91)), '91 C is above')
    not_kept(plain90, with_settings(fac, record(1, 186, 104)), '186 F is above')
    not_kept(os90, with_settings(fac, record(1, 104, 203)), '203 F is above')
    for site in (setmax.C_SITES[0], setmax.F_SITES[0]):
        odd = bytearray(plain100); odd[site] = 80
        not_kept(odd, good, "can't tell this image's maximum")
    # 5: settings refused, but an image that learns still keeps its lines (one read)
    rec = uc.hl4_record((1225, 1280), (1, 5), (4, 2), (0, 0))
    hl90 = bytearray(hl4)
    for o in setmax.C_SITES: hl90[o] = 90
    for o in setmax.F_SITES: hl90[o] = 185
    dryer = with_settings(hl4, record(0, 101, 50)); dryer[OFF:OFF + len(rec)] = rec
    assert write(hl90, dryer, tmp) == bytes(hl90[:OFF] + dryer[OFF:END] + hl90[END:]), "lines lost with the settings"
    assert SEEN['reads'] == 1 and "Keeping the dryer's learned heater lines" in SEEN['text'], SEEN
    print('PASS settings')
def points(tmp):
    """Every build of ours keeps saved on-screen points, and step 3 rebuilds the factory code from it."""
    import check_backup as cb
    body = struct.pack('<I', oscal.REC_MAGIC) + bytes(oscal.REC_LEN - 8)
    page = (body + struct.pack('<I', oscal._crc(body))).ljust(0x800, b'\xff')
    assert oscal.read_points(page) is not None
    names = [n for n in build.BUILDS if n != 'factory']
    for n in names:
        new = load(n); dryer = bytearray(new); dryer[END:SET] = page
        assert write(new, dryer, tmp)[END:SET] == page, n + ": points lost"
        r = cb.build_mod_from(bytes(dryer))
        assert r and r[0] and cb.code_sha(r[1]) == cb.FACTORY_CODE_SHA, n + ": not recognized"
    odd = bytearray(new); odd[0x3000] ^= 1
    assert cb.build_mod_from(bytes(odd)) is None, "changed factory code accepted"
    print(f'PASS points ({len(names)} builds)')
import tempfile
with tempfile.TemporaryDirectory() as t: run(os.path.join(t, 'i.bin')); settings(os.path.join(t, 'i.bin')); points(os.path.join(t, 'i.bin'))
