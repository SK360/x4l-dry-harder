# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Read and write the dryer's chip over SWD with an ST-Link, through pyOCD's command line.

Each job is ONE pyOCD connection. It starts at the fastest SWD clock that worked last time (first
time: 1800 kHz) and steps down to 950, 480 and 200 kHz if the wires can't keep up. Every read is
checked for size, and every write is read back and compared. DRYER_SWD_KHZ=480 (for example) forces
one speed. dryer.py is the command to run."""
import hashlib
import os
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "base"))
from ui import GREEN, YEL, RED, BOLD, RST  # noqa: E402

TARGET = "gd32f303cb"
MCU_FLASH_START = 0x08000000
MCU_FLASH_BYTES = 128 * 1024
SPEEDS_KHZ = (1800, 950, 480, 200)   # ST-Link V2 clock steps, fastest first
NO_PROBE = 4
LEARN_OFF, LEARN_PAGE = 0x1E800, 0x800   # learned heater lines ("+hl4" builds)
LEARN_MAGIC = b"5HLL"
LEARN_TAG = b"+hl4"              # in the build tags of every build that keeps lines in that page
SET_OFF, SET_PAGE = 0x1F800, 0x800   # the dryer's own settings: 12 bytes + CRC-32
FACTORY_MAXC = 75            # factory firmware's maximum temperature (C)
UID_BLOCK = 0x1FFFF7E0       # flash size (KB), SRAM size, reserved, 96-bit unique ID



def say(text, color=""):
    print(f"{color}{text}{RST if color else ''}", flush=True)


def fail(text):
    say(text, RED)
    sys.exit(1)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pyocd_run.py")
SPEED_CACHE = os.path.join(tempfile.gettempdir(), "dryer_swd_khz.txt")


def pyocd(*args):
    """Run pyOCD from this Python install, showing its output; return (exit code, output)."""
    # pyocd_run.py = `python -m pyocd` minus a harmless SVD-loader traceback.
    sys.stdout.flush()
    proc = subprocess.Popen([sys.executable, "-I", RUNNER, *args], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    out = bytearray()
    while True:
        chunk = proc.stdout.read1(4096)
        if not chunk:
            break
        out += chunk
        sys.stdout.buffer.write(chunk)      # passed through as-is (progress bars too)
        sys.stdout.buffer.flush()
    return proc.wait(), out.decode("utf-8", "replace")


def speeds(from_top=False):
    """Speeds to try, fastest first, starting at the one that worked last time
    (from_top: start at the fastest again, as "test" does)."""
    forced = os.environ.get("DRYER_SWD_KHZ", "").strip()
    if forced.isdigit():
        return [int(forced)]
    if from_top:
        return list(SPEEDS_KHZ)
    try:
        last = int(open(SPEED_CACHE).read().strip())
    except (OSError, ValueError):
        last = SPEEDS_KHZ[0]
    return [k for k in SPEEDS_KHZ if k <= last] or [SPEEDS_KHZ[-1]]


def remember_speed(khz):
    try:
        with open(SPEED_CACHE, "w") as f:
            f.write(f"{khz}\n")
    except OSError:
        pass


def no_probe_help():
    say("  [X] No ST-Link found (the computer can't see it).", RED)


def session(commands, done, what, from_top=False, give_up=lambda: False):
    """Run pyOCD commands in ONE connection. done() says whether it worked
    (files there, bytes right). On failure, try again at the next slower clock,
    unless give_up() says more tries won't help. Returns True, False, or NO_PROBE."""
    tried = speeds(from_top)
    for i, khz in enumerate(tried):
        if i and give_up():
            return False
        if i:
            say(f"  Didn't work at {tried[i - 1]} kHz. Trying again slower ({khz} kHz)...", YEL)
        t0 = time.monotonic()
        say(f"  > pyocd cmd ({what}, SWD {khz} kHz)")
        rc, out = pyocd("cmd", "-W", "-t", TARGET, "-f", f"{khz}k",
                        *[a for c in commands for a in ("-c", c)])
        secs = time.monotonic() - t0
        if rc == 3 or "No connected debug probes" in out or "No available debug probes" in out:
            return NO_PROBE                 # pyOCD exits 3 when there's no ST-Link at all
        if rc == 0 and done():
            remember_speed(khz)
            say(f"  ({what}: {secs:.1f} s at {khz} kHz)")
            return True
    return False


def has_size(path, size):
    return os.path.isfile(path) and os.path.getsize(path) == size


def temp_file(tag):
    fd, path = tempfile.mkstemp(prefix=f"dryer_{tag}_", suffix=".bin")
    os.close(fd)
    return path


def posix(path):
    return path.replace(os.sep, "/")


def fresh(*paths):
    for p in paths:
        if p and os.path.exists(p):
            os.remove(p)


def savemem(addr, size, path):
    return f'savemem {addr:#x} {size} "{posix(path)}"'      # quoted: paths may have spaces


def finish(result, fail_text):
    if result is NO_PROBE:
        no_probe_help()
        sys.exit(NO_PROBE)
    if not result:
        fail(fail_text)


def read_id(from_top=False):
    """The chip's 20-byte ID block."""
    out = temp_file("id")
    try:
        fresh(out)
        say("  Talking to the dryer's chip...", YEL)
        finish(session(["status", savemem(UID_BLOCK, 20, out)] + ([] if from_top else ["reset"]),
                       lambda: has_size(out, 20), "connect + read ID", from_top=from_top),
               "  [X] The chip didn't answer. Check the 4 wires, and that the dryer is unplugged from the wall.")
        with open(out, "rb") as f:
            return f.read()
    finally:
        fresh(out)


def read_all():
    """(ID block, whole 128 KB flash), read in one connection."""
    uid, out = temp_file("id"), temp_file("read")
    try:
        fresh(uid, out)
        say("  Reading the dryer's firmware...", YEL)
        finish(session([savemem(UID_BLOCK, 20, uid), savemem(MCU_FLASH_START, MCU_FLASH_BYTES, out), "reset"],
                       lambda: has_size(out, MCU_FLASH_BYTES) and has_size(uid, 20), "read"),
               "  [X] Read failed. Check the 4 wires, and that the dryer is unplugged from the wall.")
        with open(uid, "rb") as a, open(out, "rb") as b:
            return a.read(), b.read()
    finally:
        fresh(uid, out)








def firmware_crc(data):
    """The firmware's own CRC-32: 0x04C11DB7, MSB first, no final XOR."""
    crc = 0xFFFFFFFF
    for x in data:
        crc ^= x << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7 if crc & 0x80000000 else crc << 1) & 0xFFFFFFFF
    return crc


def learned_record(page):
    """(left, right) learned lines (0.1 C) and (left, right) status in a learned-limit page, or None."""
    if page[:4] != LEARN_MAGIC:
        return None
    if firmware_crc(page[:16]) != struct.unpack("<I", bytes(page[16:20]))[0]:
        return None
    return struct.unpack("<hh", bytes(page[4:8])), (page[12], page[13])


def keep_learned_lines(buf, current):
    """Carry the dryer's learned heater lines (flash page 0x0801E800) over to a learned-limit image,
    unless the image brings its own."""
    end = LEARN_OFF + LEARN_PAGE
    rec = learned_record(current[LEARN_OFF:end])
    if not rec:
        return buf
    lines = " / ".join(f"{side} {v / 10:.1f} C" if v else f"{side} none" for side, v in zip(("left", "right"), rec[0]))
    if LEARN_TAG not in bytes(buf):
        say(f"  This image has no learned heater limit: the dryer's learned lines ({lines}) will be ERASED.", YEL)
    elif bytes(buf[LEARN_OFF:end]) != b"\xff" * LEARN_PAGE:
        say(f"  This image brings its own learned lines; the dryer's ({lines}) will be REPLACED.", YEL)
    else:
        buf[LEARN_OFF:end] = current[LEARN_OFF:end]
        say(f"  Keeping the dryer's learned heater lines: {lines}.", GREEN)
    return buf


def image_max(buf):
    """Maximum (C) of an image with a raised limit, else None (factory, or can't tell)."""
    import setmax  # noqa: E402
    maxc = setmax.current_max(buf)
    if maxc in setmax.known_values()[0] and all(buf[o] == setmax.f_limit(maxc) for o in setmax.F_SITES):
        return maxc
    return None


def keep_settings(buf, current, maxc):
    """Carry the dryer's settings (flash page 0x0801F800) over, unless this image can't use them.
    A built image's own page only holds the old settings from the backup it was made from."""
    import setmax  # noqa: E402
    page = current[SET_OFF:SET_OFF + SET_PAGE]
    if firmware_crc(page[:12]) != struct.unpack("<I", page[12:16])[0]:
        say("  No valid settings saved on the dryer: using the ones in the image.", YEL)
        return buf
    unit, limit = ("F", setmax.f_limit(maxc)) if page[0] == 1 else ("C", maxc)
    temp = max(page[3], page[8])                # left / right set temperature
    if temp > limit:
        say(f"  NOT keeping the dryer's settings: {temp} {unit} is above this image's {limit} {unit} maximum.", YEL)
    else:
        buf[SET_OFF:SET_OFF + SET_PAGE] = page
        say(f"  Keeping the dryer's settings (left {page[3]} {unit}, right {page[8]} {unit}).", GREEN)
    return buf


def read_current(what="calibration"):
    dump = temp_file("current")
    try:
        say(f"  Reading what's on the dryer now, to keep its {what}...", YEL)
        fresh(dump)
        finish(session([savemem(MCU_FLASH_START, MCU_FLASH_BYTES, dump)],
                       lambda: has_size(dump, MCU_FLASH_BYTES), "read current firmware"),
               "  [X] Couldn't read the dryer. Check the wires and run this again.")
        return open(dump, "rb").read()
    finally:
        fresh(dump)


def is_onscreen(buf):
    """True for an on-screen calibration build, also with X4L: Dry Harder on top."""
    import undo  # noqa: E402
    import oscal  # noqa: E402
    return oscal.is_patched(undo.without_dry_harder(buf))


def keep_dryer_data(buf):
    """Keep what's on the dryer: on-screen calibration points, learned heater lines and settings."""
    import oscal  # noqa: E402
    import setmax  # noqa: E402
    onscreen = is_onscreen(buf)
    learns = onscreen or LEARN_TAG in bytes(buf)
    maxc = image_max(buf)
    if maxc is None and setmax.current_max(buf) != FACTORY_MAXC:
        say("  NOT keeping the dryer's settings: can't tell this image's maximum temperature.", YEL)
    if not learns and maxc is None:
        return buf          # nothing to carry over (the factory firmware)
    current = read_current("calibration" if learns else "settings")
    if onscreen:
        buf = keep_onscreen_points(buf, current)
    buf = keep_learned_lines(buf, current)      # also warns when this image would erase them
    if maxc is not None:
        buf = keep_settings(buf, current, maxc)
    return buf


def keep_onscreen_points(buf, current):
    """For an on-screen-calibration image: carry over the points already saved on the
    dryer (flash page 0x0801F000), so re-flashing doesn't lose them - but only while the
    starting values stay the same. Each point is a correction on top of the starting
    values, so with new starting values the old
    points would stack on the new values: then they're cleared."""
    import oscal  # noqa: E402
    page = current[oscal.REC_OFF:oscal.REC_OFF + oscal.REC_PAGE]
    pts = oscal.read_points(page) if is_onscreen(current) else None
    new_base = oscal.base_values(buf)
    if pts:
        n = f"{len(pts[0])} left / {len(pts[1])} right"
        if oscal.same_base(oscal.base_values(current), new_base):
            buf[oscal.REC_OFF:oscal.REC_OFF + oscal.REC_PAGE] = page
            say(f"  Keeping the dryer's {n} on-screen points (same starting values).", GREEN)
        else:
            buf[oscal.REC_OFF:oscal.REC_OFF + oscal.REC_PAGE] = b"\xff" * oscal.REC_PAGE
            say(f"  CLEARING the dryer's {n} on-screen points: the starting values changed,", YEL)
            say("  and those points were corrections to the old ones. Calibrate on the dryer", YEL)
            say("  again afterwards if you want on-screen points on top of the new values.", YEL)
    elif oscal.read_points(buf[oscal.REC_OFF:oscal.REC_OFF + oscal.REC_PAGE]):
        say("  The dryer has no saved points; using the ones in this image", YEL)
        say("  (made against these same starting values).", YEL)
    else:
        say("  No on-screen points saved yet.")
    return buf


def write(image, name, keep=True, yes=False):
    """Flash a 128 KB image, then read it back and compare every byte. keep: carry over the dryer's own
    settings, learned lines and calibration points. False for a restore, which must be byte-exact.
    Returns False if canceled; exits with a message if it fails."""
    if len(image) != MCU_FLASH_BYTES or image in (b"\xff" * MCU_FLASH_BYTES, b"\x00" * MCU_FLASH_BYTES):
        fail(f"  [X] {name} is blank or not {MCU_FLASH_BYTES} bytes.")
    image = bytes(keep_dryer_data(bytearray(image)) if keep else image)
    say("")
    say("  =====================================================================", RED)
    say("   ABOUT TO OVERWRITE THE DRYER'S FIRMWARE", RED + BOLD)
    say(f"   Firmware   : {name}", RED)
    say(f"   sha256     : {sha256(image)}", RED)
    say("   The dryer must be UNPLUGGED from the wall. Don't touch the wires")
    say("   until this finishes (10-30 seconds).")
    say("  =====================================================================", RED)
    if not yes:
        try:
            answer = input("  Type 1 and press Enter to flash (anything else cancels): ").strip()
        except EOFError:
            answer = ""
        if answer != "1":
            say("  Canceled. Nothing was written.", YEL)
            return False

    tmp = temp_file("write")
    back = temp_file("verify")
    state = {"mismatch": False, "mismatches": 0}

    def verified():
        ok = has_size(back, MCU_FLASH_BYTES) and open(back, "rb").read() == image
        state["mismatch"] = has_size(back, MCU_FLASH_BYTES) and not ok
        if state["mismatch"]:
            state["mismatches"] += 1
            say("  [!] Read-back didn't match the file.", YEL)
        fresh(back)
        return ok

    try:
        with open(tmp, "wb") as f:
            f.write(image)
        fresh(back)
        say("  Writing, then reading it back to check every byte...", YEL)
        result = session(["reset halt", f'load "{posix(tmp)}" {MCU_FLASH_START:#x}',
                          savemem(MCU_FLASH_START, MCU_FLASH_BYTES, back), "reset"],
                         verified, "write + verify",
                         give_up=lambda: state["mismatches"] >= 2)   # a wrong read-back twice: stop
        if result is NO_PROBE:
            finish(result, "")
        if not result:
            if state["mismatch"]:
                fail("  [X] VERIFY FAILED: what's on the dryer doesn't match the file.\n"
                     "      Re-seat the wires and run this again.")
            fail("  [X] Writing failed. Re-seat the wires and run this again.\n"
                 "      (A half-written dryer is fine: it can always be flashed again.)")
        say("  [OK] Verified: all 131072 bytes match.", GREEN)
        return True
    finally:
        fresh(tmp, back)
