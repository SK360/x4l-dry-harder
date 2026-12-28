# X4L: Dry Harder - builds every firmware image from your own factory backup. MIT license (see LICENSE)
"""python build.py OUT.bin [--build full] [--backup MY_FACTORY_BACKUP.bin] [--max 100] [--onto IMAGE.bin]

For developers: "dryer.py flash" builds and installs in one go. This only writes a finished 128 KB image.
No dryer is needed. Each build includes the one before:

  base       100 C maximum, on-screen calibration and Always On (from Faux Pi)
  status     + readings on the serial header
  commands   + serial commands
  limit      + heater limit you set yourself
  learned    + heater limit the dryer learns (instead of "limit")
  full       learned + the update command + the wireless updater          (default)
  factory    the backup, unchanged

--onto adds our parts to an image Faux Pi's own kit made (its MY_MOD_..C.bin) instead of our base.
--recompile makes the stored code in base/compiled.json again. Needs requirements-dev.txt and clang.
"""
import argparse, functools, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
for p in ('base', 'flash', 'firmware', 'wireless', 'tests/emulator', 'tests'):
    p = os.path.join(HERE, *p.split('/'))
    if p not in sys.path: sys.path.insert(0, p)
BUILDS = ('factory', 'base', 'status', 'commands', 'limit', 'learned', 'full')
MAXIMUMS = (90, 95, 100)

def base_image(maxc):
    import mkimg, percal, setmax
    img = bytearray(mkimg.oscal(mkimg.base_from_percal(percal.read_values())))
    if maxc != 90: setmax.apply(img, maxc)
    return bytes(img)

def clear_for_updates(img):
    """Blank the 36 bytes some dryers have in the update record's page: zeros that Verhogladov's
    90 C mod and factory image bring along. Nothing in the firmware points to
    them, they stay in the backup, and a restore puts them back. Anything else in the updater's space stops here."""
    import factory
    a, b = factory.DATA_AREAS[0]
    img = img[:a] + b'\xff' * (b - a) + img[b:]
    used = [i for i in range(0xC000, 0x1E800) if img[i] != 0xFF]
    if used:
        raise SystemExit(f"  [X] The space for wireless updates isn't blank (first at {used[0]:#x}). Nothing was changed.\n"
                         "      The firmware without wireless updates doesn't need that space:  --build learned")
    return img

def add(name, base):
    """Our parts on top of a base image (bytes)."""
    if name == 'base': return base
    import dryer_status as us, dryer_control as uc
    status = bytes(us.apply(base))
    if name == 'status': return status
    how = {'commands': {}, 'limit': dict(hl=True)}.get(name, dict(hl=True, learn=True))
    img = bytes(uc.apply(status, **how))
    if name != 'full': return img
    import update_command as ac, build_updater as bu
    img = clear_for_updates(img)
    with open(os.path.join(HERE, 'wireless', 'updater.bin'), 'rb') as f: updater = f.read()
    return bu.add_updater(ac.add_command(img), updater)

@functools.lru_cache(None)
def image(name='full', maxc=100):
    """One finished image as bytes, from the factory backup named by DRYER_BACKUP."""
    import mkimg
    return bytes(mkimg.FAC) if name == 'factory' else add(name, base_image(maxc))

if __name__ == '__main__':
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('out', nargs='?'); a.add_argument('--build', choices=BUILDS, default='full')
    a.add_argument('--backup'); a.add_argument('--max', type=int, choices=MAXIMUMS, default=100); a.add_argument('--onto')
    a.add_argument('--recompile', action='store_true')
    p = a; a = p.parse_args()
    if not a.out and not a.recompile: p.error('name the file to write')
    if a.backup: os.environ['DRYER_BACKUP'] = a.backup
    if a.recompile:
        import compiled
        compiled.forget()
        for m in MAXIMUMS:
            for b in BUILDS[1:]: image(b, m)
        print(compiled.save(), "pieces of code in", compiled.FILE)
        if not a.out: sys.exit()
    import hashlib
    if a.onto:
        with open(a.onto, 'rb') as f: img = add(a.build, f.read())
    else: img = image(a.build, a.max)
    with open(a.out, 'wb') as f: f.write(img)
    print(f"{a.out}: {a.build}, {len(img)} bytes, sha256 {hashlib.sha256(img).hexdigest()}")
