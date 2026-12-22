# X4L: Dry Harder - MIT license (see LICENSE)
"""Set up, back up, flash and restore a Creality SpacePi X4L dryer with an ST-Link.

  python3 dryer.py setup        once: installs what's needed into this folder (needs internet)
  python3 dryer.py test         checks the ST-Link's voltage with you, then the connection
  python3 dryer.py backup       saves the dryer's firmware and checks it's a version we know
  python3 dryer.py flash        builds the firmware from that backup and installs it
  python3 dryer.py restore      puts the factory firmware back
  python3 dryer.py update-file  makes a file for a wireless update (docs/wireless-updates.md)

Read docs/install.md first. On Windows, type "py" instead of "python3".
"""
import argparse
import datetime
import hashlib
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VENV = os.path.join(HERE, ".venv")
VENV_PY = os.path.join(VENV, "Scripts", "python.exe") if os.name == "nt" else os.path.join(VENV, "bin", "python")
BACKUPS = os.environ.get("DRYER_BACKUPS") or os.path.join(HERE, "backups")
RUNNER = os.path.join(HERE, "flash", "pyocd_run.py")
TARGET = "gd32f303cb"
UDEV = "/etc/udev/rules.d/49-x4l-stlink.rules"
FACTORY_FILE, ID_FILE = "MY_FACTORY_BACKUP.bin", "board_id.bin"
for folder in ("flash", "base"):
    sys.path.insert(0, os.path.join(HERE, folder))


def stop(text):
    print("\n  [X] " + text)
    sys.exit(1)


# ------------------------------------------------------------------ setup
def cmd_setup(_a):
    if not (3, 8) <= sys.version_info[:2]:
        stop("Python 3.8 or newer is needed.")
    def run(*cmd, why):
        if subprocess.run([VENV_PY, *cmd]).returncode:
            stop(why)
    print("  [1/5] A private Python environment in .venv")
    if subprocess.run([sys.executable, "-m", "venv", VENV]).returncode:
        stop("Couldn't make it. On Debian or Ubuntu, first run:  sudo apt install python3-venv")
    print("  [2/5] Python packages (a minute or two)")
    run("-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r", os.path.join(HERE, "requirements.txt"),
        why="The packages didn't install. The message above says why. With a very new Python, try 3.12 or 3.13.")
    print("  [3/5] Support for the dryer's chip (1 to 3 minutes)")
    if not chip_support():
        subprocess.run([VENV_PY, RUNNER, "pack", "install", TARGET])
        if not chip_support():
            stop("Chip support didn't install. Check the internet connection and run setup again.")
    print("  [4/5] Permission to use the ST-Link")
    if sys.platform.startswith("linux") and not os.path.exists(UDEV):
        print("        Linux needs a rule for this. Run these two commands, then unplug and replug the ST-Link:\n")
        print(f"""        echo 'SUBSYSTEMS=="usb", ATTRS{{idVendor}}=="0483", MODE="0666", TAG+="uaccess"' | sudo tee {UDEV}""")
        print("        sudo udevadm control --reload-rules && sudo udevadm trigger\n")
    elif os.name == "nt":
        print("        If the test step can't find the ST-Link, install its driver: see docs/install.md")
    else:
        print("        Not needed on this computer.")
    print("  [5/5] Self-check")
    run("-c", SELF_CHECK, why="Something didn't install properly. The message above says what.")
    run(RUNNER, "--version", why="The flashing tool, pyOCD, doesn't start. The message above says why.")
    print("\n  [OK] Setup finished. Next:  python3 dryer.py test")


SELF_CHECK = f"""import sys
sys.path[:0] = [{os.path.join(HERE, 'base')!r}, {os.path.join(HERE, 'flash')!r}]
import capstone, factory, flasher, safety, oscal, oscal_build
assert oscal_build.assemble()[0] == oscal.CODE, 'the assembler gives different code'
"""


def chip_support():
    out = subprocess.run([VENV_PY, RUNNER, "list", "--targets"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return TARGET in out.stdout.decode("utf-8", "replace").lower()


def use_venv():
    """Carry on inside .venv, so nobody has to activate it."""
    if os.path.normcase(os.path.abspath(sys.prefix)) == os.path.normcase(VENV) or os.environ.get("DRYER_FAKE_STLINK"):
        return
    if not os.path.exists(VENV_PY):
        stop("Run setup first:  python3 dryer.py setup")
    sys.exit(subprocess.run([VENV_PY, os.path.abspath(__file__), *sys.argv[1:]]).returncode)


# ------------------------------------------------------------------ boards
def board_name(block):
    """'B-<24 hex>' from the chip's ID block, so one board's backup can't go onto another."""
    if len(block) == 20:
        (flash_kb,), uid = struct.unpack("<H", block[:2]), block[8:20]
        if flash_kb == 128 and uid not in (b"\xff" * 12, b"\x00" * 12):
            return "B-" + uid.hex().upper()
    stop("This chip's ID doesn't look like the X4L's. Nothing was changed.")


def save_new(path, data):
    """Write a file that must not exist yet, and check what landed on the disk."""
    with open(path, "xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    with open(path, "rb") as f:
        if f.read() != data:
            stop(f"{path} didn't save correctly. Check the disk.")


def log(folder, text):
    with open(os.path.join(folder, "log.txt"), "a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {text}\n")


def factory_backup(folder):
    """This board's factory firmware, checked again every time it's used."""
    import factory
    path = os.path.join(folder, FACTORY_FILE)
    if not os.path.isfile(path):
        stop(f"No backup of this dryer on this computer ({os.path.basename(folder)}).\n"
             "      Run first:  python3 dryer.py backup")
    with open(path, "rb") as f:
        data = f.read()
    if factory.check(data)[0] not in ("FACTORY", "SETTINGS"):
        stop(f"{path}\n      isn't factory firmware for this dryer any more. Nothing was changed.\n"
             "      Put your saved copy back, or move this file away and run backup again.")
    return path, data


def connect(first=False):
    """The safety warning, then which board this is."""
    import flasher
    import safety
    if not safety.go(first):
        sys.exit(1)
    block = flasher.read_id(from_top=first)
    name = board_name(block)
    print(f"  This dryer: {name}")
    return name, os.path.join(BACKUPS, name)


# ------------------------------------------------------------------ commands
def cmd_test(_a):
    _name, folder = connect(first=True)
    known = os.path.isfile(os.path.join(folder, FACTORY_FILE))
    print("\n  [OK] Connected. Next:  python3 dryer.py " + ("flash   (this dryer is already backed up)" if known else "backup"))


def cmd_backup(_a):
    import factory
    import flasher
    import safety
    if not safety.go():
        sys.exit(1)
    block, data = flasher.read_all()
    name = board_name(block)
    folder = os.path.join(BACKUPS, name)
    os.makedirs(folder, exist_ok=True)
    stamp, n = f"{datetime.datetime.now():%Y%m%d-%H%M%S}", 1
    dated = os.path.join(folder, f"read_{stamp}.bin")
    while os.path.exists(dated):
        n += 1
        dated = os.path.join(folder, f"read_{stamp}_{n}.bin")
    save_new(dated, data)
    status, original = factory.check(data)
    log(folder, f"backup: {status}, sha256 {hashlib.sha256(data).hexdigest()}")
    print(f"\n  This dryer: {name}\n  Saved {dated}")
    if status == "UNREADABLE":
        stop("The dryer didn't read correctly (blank or the wrong size). Re-seat the wires and run backup again.")
    if status == "DIFFERENT":
        stop("This dryer's program is a version we don't know. DON'T flash it.\n"
             "      What was read is saved above. Nothing on the dryer was changed.")
    id_path, path = os.path.join(folder, ID_FILE), os.path.join(folder, FACTORY_FILE)
    if not os.path.exists(id_path):
        save_new(id_path, block)
    if os.path.exists(path):
        factory_backup(folder)
        print("  The factory backup saved earlier is still good, and was kept.")
    else:
        save_new(path, original)
        print(f"  Saved {path}")
        if status == "MODDED":
            print("  This dryer already had modified firmware. The factory version was rebuilt from it,\n"
                  "  and its program code matches the factory's exactly.")
    print("\n  [OK] Backup checked. Copy that folder somewhere safe: it's your way back to factory.\n"
          "       Next:  python3 dryer.py flash")


def cmd_flash(a):
    import flasher
    _name, folder = connect()
    path, _data = factory_backup(folder)
    os.environ["DRYER_BACKUP"] = path
    import build
    print(f"  Building: {a.build}, up to {a.max} C...")
    img = build.image(a.build, a.max)
    if a.max != 100:
        print("  Note: our firmware has only run on a real dryer at the 100 C maximum. Stay with the first runs.")
    label = f"X4L: Dry Harder, {a.build}, {a.max} C maximum"
    ok = done(folder, label, lambda: flasher.write(img, label))
    if ok:
        print("\n  [OK] Installed. Remove the ST-Link and its wires, count your pins, and close the case\n"
              "       before you plug the dryer in. Then teach it each heater's limit: docs/heater-limit.md")


def cmd_restore(_a):
    import flasher
    _name, folder = connect()
    _path, data = factory_backup(folder)
    print("  This erases our firmware, the learned heater limits and any on-screen calibration points.")
    if done(folder, "factory firmware", lambda: flasher.write(data, "Creality's factory firmware", keep=False)):
        print("\n  [OK] The factory firmware is back.")


def done(folder, label, job):
    """Run a write and log how it went, also when it fails."""
    result = "FAILED"
    try:
        ok = job()
        result = "installed and checked" if ok else "canceled"
    finally:
        log(folder, f"{label}: {result}")
    if not ok:
        sys.exit(3)
    return ok


def cmd_update_file(a):
    boards = sorted(d for d in (os.listdir(BACKUPS) if os.path.isdir(BACKUPS) else ())
                    if os.path.isfile(os.path.join(BACKUPS, d, FACTORY_FILE)))
    if a.board:
        boards = [b for b in boards if b == a.board]
    if len(boards) != 1:
        stop("No backup found. Run backup first." if not boards else
             "More than one dryer is backed up here. Add  --board  and one of:\n        " + "\n        ".join(boards))
    folder = os.path.join(BACKUPS, boards[0])
    path, factory_image = factory_backup(folder)
    os.environ["DRYER_BACKUP"] = path
    import build
    import make_update as mu
    img = build.image("full", a.max)
    with open(os.path.join(HERE, "wireless", "updater.bin"), "rb") as f:
        updater = f.read()
    out = a.out or os.path.join(folder, "update.fpup")
    try:
        want, _ = mu.factory_page(path, path)
        data = mu.make(img, bytes.fromhex(boards[0][2:]), updater, want, a.version,
                       {None: 0, "left": 1, "right": 2, "both": 3}[a.relearn], False)
    except mu.Refused as e:
        stop(f"Not made: {e}")
    with open(out, "wb") as f:
        f.write(data)
    print(f"  [OK] {out}\n       Only for the dryer {boards[0]}. How to send it: docs/wireless-updates.md")


def main():
    p = argparse.ArgumentParser(prog="dryer.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", metavar="command")
    for name in ("setup", "test", "backup", "restore"):
        sub.add_parser(name)
    f = sub.add_parser("flash")
    f.add_argument("--build", choices=("base", "status", "commands", "limit", "learned", "full"), default="full",
                   help="how much to include (docs/developing.md)")
    f.add_argument("--max", type=int, choices=(90, 95, 100), default=100, help="highest temperature setting")
    u = sub.add_parser("update-file")
    u.add_argument("--out")
    u.add_argument("--board")
    u.add_argument("--version")
    u.add_argument("--relearn", choices=("left", "right", "both"))
    u.add_argument("--max", type=int, choices=(90, 95, 100), default=100)
    a = p.parse_args()
    if not a.cmd:
        p.print_help()
        return
    if a.cmd != "setup":
        use_venv()
    {"setup": cmd_setup, "test": cmd_test, "backup": cmd_backup, "flash": cmd_flash, "restore": cmd_restore,
     "update-file": cmd_update_file}[a.cmd](a)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n  Stopped.")
        sys.exit(130)
