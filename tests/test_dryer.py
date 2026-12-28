# X4L: Dry Harder - MIT license (see LICENSE)
"""python test_dryer.py       Needs DRYER_BACKUP (see docs/developing.md). Runs dryer.py as a person would, typing
the answers, with a fake ST-Link and chip: test, backup, flash, restore, and the ways each must stop."""
import glob, os, struct, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.join(HERE, '..')
sys.path.insert(0, ROOT)
import build, factory, dryer_control as uc
FAC = build.image('factory'); FULL = build.image('full')
NAME = 'B-' + bytes(range(0x30, 0x3C)).hex().upper()          # the fake chip's ID

class Bench:
    def __init__(self, tmp, chip):
        self.t = tempfile.mkdtemp(dir=tmp); self.chip_file = os.path.join(self.t, 'chip.bin'); self.set(chip)
        self.folder = os.path.join(self.t, 'backups', NAME); self.text = ''
    def set(self, data):
        with open(self.chip_file, 'wb') as f: f.write(data)
    def chip(self):
        with open(self.chip_file, 'rb') as f: return f.read()
    def run(self, *cmd, typed='', scenario='ok'):
        env = dict(os.environ, DRYER_FAKE_STLINK=os.path.join(HERE, 'emulator', 'fake_stlink.py'), DRYER_FAKE_SCENARIO=scenario,
                   DRYER_FAKE_MEM=self.chip_file, DRYER_BACKUPS=os.path.join(self.t, 'backups'), TMPDIR=self.t, TEMP=self.t)
        env.pop('DRYER_BACKUP')
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'dryer.py'), *cmd], input=typed.encode(), env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.text = r.stdout.decode('utf-8', 'replace')
        assert 'Traceback' not in self.text, self.text[-1500:]
        return r.returncode
    def file(self, name):
        with open(os.path.join(self.folder, name), 'rb') as f: return f.read()

def normal(tmp):
    b = Bench(tmp, FAC)
    assert b.run('test', typed='3.31\n3.3\n') == 0 and '[OK] Connected' in b.text, b.text
    assert 'cidr=0x0' not in b.text and 'cidr=0x123' in b.text, "hides the wrong warnings"
    assert b.run('flash', typed='3.3\n1\n') == 1 and 'No backup of this dryer' in b.text and b.chip() == FAC, b.text
    assert b.run('backup', typed='3.3\n') == 0, b.text
    assert b.file('MY_FACTORY_BACKUP.bin') == FAC and len(b.file('board_id.bin')) == 20
    assert b.run('flash', typed='3.3\n1\n') == 0, b.text
    assert b.chip() == FULL, "not the firmware build.py makes"
    # the dryer learns, and its owner changes a setting: a second flash must keep both
    used = bytearray(b.chip()); rec = uc.hl4_record((1225, 1280), (1, 5), (4, 2), (0, 0)); used[0x1E800:0x1E800 + len(rec)] = rec
    s = bytes((0, 1, 35, 100, 7, 9, 0, 45, 60, 3, 12, 0)); import flasher
    used[0x1F800:0x1F810] = s + struct.pack('<I', flasher.firmware_crc(s)); b.set(used)
    assert b.run('flash', typed='3.3\n1\n') == 0 and b.chip() == bytes(used), b.text
    # a backup now rebuilds the factory code, and doesn't touch the saved one
    assert b.run('backup', typed='3.3\n') == 0 and b.file('MY_FACTORY_BACKUP.bin') == FAC, b.text
    assert b.run('restore', typed='3.3\n1\n') == 0 and b.chip() == FAC, b.text
    assert b.run('update-file') == 0 and b.file('update.fpup')[:4] == b'FPUP', b.text
    assert b.file('log.txt').count(b'installed and checked') == 3
    # first backup taken from a dryer that already runs our firmware
    n = Bench(tmp, used); assert n.run('backup', typed='3.3\n') == 0, n.text
    assert factory.check(n.file('MY_FACTORY_BACKUP.bin'))[0] in ('FACTORY', 'SETTINGS') and 'already had modified' in n.text

def leftover_data(tmp):
    """Some dryers have 36 bytes of data where the update record goes, zeros after
    Verhogladov's 90 C mod (GitHub issue 1)."""
    chip = bytearray(FAC); chip[0x1DDD0:0x1DDF4] = bytes(range(1, 37)); chip = bytes(chip)
    b = Bench(tmp, chip)
    assert b.run('backup', typed='3.3\n') == 0 and b.file('MY_FACTORY_BACKUP.bin') == chip, b.text
    assert b.run('flash', typed='3.3\n1\n') == 0 and b.chip() == FULL, b.text
    assert b.run('update-file') == 0 and b.file('update.fpup')[:4] == b'FPUP', b.text
    assert b.run('restore', typed='3.3\n1\n') == 0 and b.chip() == chip, b.text
    # the way that dryer's owner got going: "learned" first, the full build later
    assert b.run('flash', '--build', 'learned', typed='3.3\n1\n') == 0 and b.chip()[0x1DDD0:0x1DDF4] == chip[0x1DDD0:0x1DDF4], b.text
    assert b.run('flash', typed='3.3\n1\n') == 0 and b.chip() == FULL, b.text
    # anything else in that space: a plain message
    img = bytearray(build.image('learned')); img[0x1D900] = 0
    try: build.clear_for_updates(bytes(img))
    except SystemExit as e: assert '0x1d900' in str(e) and '--build learned' in str(e)
    else: raise AssertionError("didn't stop")

def stops(tmp):
    b = Bench(tmp, FAC)
    for typed in ('4.70\n', '5\n', 'q\n', '', '3.3\nq\n', '3.3\n5\n'):              # too much voltage, or no clear answer
        assert b.run('test', typed=typed) == 1 and '[OK]' not in b.text and 'pyocd' not in b.text, (typed, b.text)
    for scenario, code in (('noprobe', 4), ('nochip', 1)):
        assert b.run('test', typed='3.3\n3.3\n', scenario=scenario) == code, (scenario, b.text)
        assert b.run('backup', typed='3.3\n', scenario=scenario) == code and not os.path.exists(b.folder), b.text
    assert b.run('backup', typed='3.3\n', scenario='slowonly') == 0, b.text          # long wires: steps down by itself
    assert b.run('flash', typed='3.3\n\n') == 3 and b.chip() == FAC, b.text           # not confirmed
    assert b.run('flash', typed='3.3\n1\n', scenario='badwrite') == 1 and 'VERIFY FAILED' in b.text, b.text
    b.set(FAC)
    # a damaged or swapped backup is never flashed or used
    p = os.path.join(b.folder, 'MY_FACTORY_BACKUP.bin'); bad = bytearray(FAC); bad[0x3000] ^= 1
    for data in (bytes(bad), FULL, FAC[:100]):
        with open(p, 'wb') as f: f.write(data)
        for cmd in ('restore', 'flash', 'backup'):
            assert b.run(cmd, typed='3.3\n1\n') == 1 and b.chip() == FAC, (cmd, b.text)
        assert b.file('MY_FACTORY_BACKUP.bin') == data, "a backup file was overwritten"

def unknown(tmp):
    bad = bytearray(FAC); bad[0x3000] ^= 1
    for data in (bytes(bad), b'\xff' * len(FAC)):
        b = Bench(tmp, data)
        assert b.run('backup', typed='3.3\n') == 1 and not os.path.exists(os.path.join(b.folder, 'MY_FACTORY_BACKUP.bin')), b.text
        assert len(glob.glob(os.path.join(b.folder, 'read_*.bin'))) == 1, "what was read wasn't saved"
        assert b.run('flash', typed='3.3\n1\n') == 1 and b.chip() == data, b.text

if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as t:
        for f in (normal, leftover_data, stops, unknown): f(t); print('PASS', f.__name__, flush=True)
