# X4L: Dry Harder - fetches the Faux Pi kit that everything here builds on. MIT license (see LICENSE)
"""python get_kit.py [--check]      Needs git and an internet connection.

Downloads one exact version of the Faux Pi kit by OzarkVigilanceCommittee into kit/ and applies our
small fixes from kit-changes/kit.patch. It never changes a kit/ folder that is already there,
because the kit keeps your dryer's backups inside it. --check only says whether kit/ is right.
"""
import os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
KIT, PATCH = os.path.join(HERE, 'kit'), os.path.join(HERE, 'kit-changes', 'kit.patch')
URL = 'https://github.com/OzarkVigilanceCommittee/Faux-Pi.git'
VERSION = '501946cd3f6bf30a8fa6e4c221b85d575d3d0089'      # V8.8(b), main on 2026-12-21


def git(*args, folder=KIT, quiet=False):
    return subprocess.run(['git', '-c', 'core.autocrlf=false', '-C', folder, *args],
                          capture_output=quiet, text=True)


def is_right():
    head = git('rev-parse', 'HEAD', quiet=True)
    return (os.path.isdir(os.path.join(KIT, '.git')) and head.stdout.strip() == VERSION
            and git('apply', '--reverse', '--check', PATCH, quiet=True).returncode == 0)


def main():
    if os.path.exists(KIT):
        if is_right():
            print('kit/ is ready.'); return 0
        print('kit/ is there, but it is not the version we need with our fixes on it.\n'
              'Copy kit/backups somewhere safe, move the kit folder away, and run this again.')
        return 1
    if '--check' in sys.argv:
        print('kit/ is missing. Run:  python get_kit.py'); return 1
    os.mkdir(KIT)
    for step in (('init', '-q'), ('fetch', '-q', '--depth', '1', URL, VERSION),
                 ('checkout', '-q', '--detach', 'FETCH_HEAD'), ('apply', PATCH)):
        if git(*step).returncode:
            print(f'Stopped: "git {step[0]}" failed. Delete the unfinished kit folder and try again.'); return 1
    print('kit/ is ready.'); return 0


if __name__ == '__main__':
    sys.exit(main())
