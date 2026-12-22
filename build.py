# X4L: Dry Harder - builds every firmware image from your own factory backup. MIT license (see LICENSE)
"""python build.py OUT.bin [--build full] [--backup MY_FACTORY_BACKUP.bin] [--max 100]

Builds a finished 128 KB image from your own dryer's factory backup (the kit's backup step makes
it; or set DFK_FACTORY). Nothing is flashed and no dryer is needed. Each build includes the one before:

  onscreen   the kit's own on-screen calibration build, nothing of ours
  status     + readings on the serial header
  commands   + serial commands
  limit      + heater limit you set yourself
  learned    + heater limit the dryer learns (instead of "limit")
  full       learned + the update command + the wireless updater          (default)
  factory    the backup, unchanged

Needs: python get_kit.py, pip install -r requirements.txt, and clang (for "full" only).
"""
import argparse, functools, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
if not os.path.exists(os.path.join(HERE, 'kit', 'tools', 'dry_harder.py')):
    sys.exit("The Faux Pi kit isn't here yet. Run:  python get_kit.py")
for p in ('kit/tools', 'kit/dev', 'firmware', 'wireless'):
    p = os.path.join(HERE, *p.split('/'))
    if p not in sys.path: sys.path.insert(0, p)
BUILDS = ('factory', 'onscreen', 'status', 'commands', 'limit', 'learned', 'full')

@functools.lru_cache(None)
def image(name='full', maxc=100):
    """One finished image as bytes. Reads the factory backup named by DFK_FACTORY."""
    import mkimg, percal, setmax
    if name == 'factory': return bytes(mkimg.FAC)
    if name == 'onscreen':
        img = bytearray(mkimg.oscal(mkimg.base_from_percal(percal.read_values())))
        if maxc != 90: setmax.apply(img, maxc)
        return bytes(img)
    import dryer_status as us, dryer_control as uc
    if name == 'status': return bytes(us.apply(image('onscreen', maxc)))
    if name == 'full':
        import update_command as ac, build_updater as bu
        with open(os.path.join(HERE, 'wireless', 'updater.bin'), 'rb') as f: updater = f.read()
        return bu.add_updater(ac.add_command(image('learned', maxc)), updater)
    how = {'commands': {}, 'limit': dict(hl=True), 'learned': dict(hl=True, learn=True)}[name]
    return bytes(uc.apply(image('status', maxc), **how))

if __name__ == '__main__':
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('out'); a.add_argument('--build', choices=BUILDS, default='full')
    a.add_argument('--backup'); a.add_argument('--max', type=int, choices=(90, 95, 100), default=100)
    a = a.parse_args()
    if a.backup: os.environ['DFK_FACTORY'] = a.backup
    import hashlib
    img = image(a.build, a.max)
    with open(a.out, 'wb') as f: f.write(img)
    print(f"{a.out}: {a.build}, {len(img)} bytes, sha256 {hashlib.sha256(img).hexdigest()}")
