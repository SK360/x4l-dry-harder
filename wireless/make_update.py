# X4L: Dry Harder - MIT license (see LICENSE)
"""python make_update.py IMAGE.bin OUT.fpup --board-id-file FILE [--version TEXT] [--relearn left|right|both]

Makes the file for a wireless update from a finished 128 KB image (formats: update-format.md).
FILE is board_id.bin, which "dryer.py backup" saves. "dryer.py update-file" does all of this for you.

Options:  --factory BACKUP.bin    what the first page is compared with (default: MY_FACTORY_BACKUP.bin
                                  next to the image, else the known factory first page)
          --allow-no-command      make a file even though the firmware can't be updated wirelessly again
Needs only plain Python; updater.bin must sit next to this script."""
import argparse, os, re, struct, sys

HERE = os.path.dirname(os.path.abspath(__file__))
FLASH, SIZE = 0x08000000, 0x20000
MAIN, MAIN_END, PAGE = 0x08000800, 0x0800C000, 0x800
UPDATER, UPDATER_END = 0x08018000, 0x0801A000
RECORD, DATA_PAGES = 0x0801D800, 0x0801E800
FACTORY_START = 0x08000241
FACTORY_PAGE0_CRC = 0x56D875A9      # CRC of the factory's first page (a checksum only, no firmware bytes)
UI_HOOK = 0x08004752                # where update_command.py hooks the firmware's 100 ms tick


class Refused(Exception):
    pass


def crc(data, c=0xFFFFFFFF):
    """The firmware's CRC-32 (CRC-32/MPEG-2)."""
    table = crc.table
    for b in data:
        c = ((c << 8) & 0xFFFFFFFF) ^ table[(c >> 24) ^ b]
    return c


def _table():
    out = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7 if c >> 31 else c << 1) & 0xFFFFFFFF
        out.append(c)
    return out


crc.table = _table()
assert crc(b"123456789") == 0x0376E6E7


def at(img, a, n):
    return img[a - FLASH:a - FLASH + n]


def blank(img, a, b):
    return all(x == 0xFF for x in img[a - FLASH:b - FLASH])


def board_id(block):
    """The 20-byte block read from 0x1FFFF7E0: flash size (2), RAM size (2), reserved (4), ID (12)."""
    if len(block) != 20:
        raise Refused("That board ID file is %d bytes, not 20. Use the board_id.bin that 'dryer.py backup' saves."
                      % len(block))
    flash_kb = struct.unpack_from("<H", block)[0]
    uid = block[8:20]
    if flash_kb != 128 or uid in (b"\xff" * 12, b"\0" * 12):
        raise Refused("That board ID file doesn't look like a reading of the dryer's chip. Read the board again.")
    return uid


def has_update_command(img):
    """True if update_command.py's code is there AND the firmware's tick goes to it."""
    h, l = struct.unpack("<2H", at(img, UI_HOOK, 4))
    if h & 0xF800 != 0xF000 or l & 0xD000 != 0xD000:        # not a BL
        return False
    s = h >> 10 & 1
    i1, i2 = 1 ^ (l >> 13 & 1) ^ s, 1 ^ (l >> 11 & 1) ^ s
    off = (s << 24 | i1 << 23 | i2 << 22 | (h & 0x3FF) << 12 | (l & 0x7FF) << 1) - (s << 25)
    target = UI_HOOK + 4 + off
    for base in range(target & ~0xFF, max(MAIN, target - 0x800), -0x100):
        if not MAIN <= base < MAIN_END - 12:
            continue
        code = at(img, base, 0x800)
        first = struct.unpack_from("<I", code)[0]
        if first == target | 1 and b"!LU1*28\0" in code and b"!LU0*29\0" in code:
            return True
    return False


def version_text(img):
    """The boot line, shortened to 23 characters with the build tag kept."""
    m = re.search(rb"FauxPi [ -~]*", at(img, MAIN, MAIN_END - MAIN))
    if not m:
        return "unnamed firmware"
    line = m.group(0).decode()
    if len(line) <= 23:
        return line
    words = line.split()
    kit = words[1] if len(words) > 1 else ""
    temp = next((w for w in words if re.fullmatch(r"\d+C", w)), "")
    tags = words[-1].split("+")
    tag = "".join("+" + t for t in tags[1:] if t not in ("stat", "ctl"))
    for parts in (("FauxPi", kit, temp, tag), (kit, temp, tag), (temp, tag), (tag,)):
        text = " ".join(p for p in parts if p)
        if len(text) <= 23:
            return text
    return tag[-23:]


def factory_page(image_path, factory):
    """(CRC the first page must have, where that came from)."""
    if factory is None:
        beside = os.path.join(os.path.dirname(os.path.abspath(image_path)), "MY_FACTORY_BACKUP.bin")
        factory = beside if os.path.isfile(beside) else None
    if factory is None:
        return FACTORY_PAGE0_CRC, "the known factory first page"
    with open(factory, "rb") as f:
        ref = f.read()
    if len(ref) != SIZE or struct.unpack_from("<I", ref, 4)[0] != FACTORY_START:
        raise Refused("%s isn't a factory backup (128 KB, starting the factory way)." % factory)
    return crc(ref[:PAGE]), os.path.basename(factory)


def make(img, uid, updater, page0_want, version=None, relearn=0, allow_no_command=False):
    """The update file for a finished image."""
    if len(img) != SIZE:
        raise Refused("The image is %d bytes. A finished image is exactly 131072 bytes (128 KB)." % len(img))

    page = bytearray(img[:PAGE])
    start = struct.unpack_from("<I", page, 4)[0]
    if start not in (FACTORY_START, struct.unpack_from("<I", updater, 4)[0]):
        raise Refused("The first page starts at 0x%08X, which is neither the factory's start nor the updater's. "
                      "This can only be installed with the ST-Link." % start)
    struct.pack_into("<I", page, 4, FACTORY_START)
    if crc(page) != page0_want:
        raise Refused("The first page isn't the factory one. A wireless update never changes it, so this firmware "
                      "can only be installed with the ST-Link.")

    if not blank(img, MAIN_END, UPDATER):
        raise Refused("There is something beyond 0x0800BFFF: the firmware is too long for a wireless update, or "
                      "something has been written into the holding area.")
    have = at(img, UPDATER, UPDATER_END - UPDATER)
    if not blank(img, UPDATER, UPDATER_END) and have != updater + b"\xff" * (len(have) - len(updater)):
        raise Refused("The updater area holds something that isn't the known updater.")
    if not blank(img, UPDATER_END, RECORD):
        raise Refused("The spare area above the updater isn't blank.")
    if not blank(img, RECORD, DATA_PAGES):
        raise Refused("The update record pages aren't blank. Make the file from a freshly built image, not from "
                      "one read back off the dryer.")

    fw = at(img, MAIN, MAIN_END - MAIN).rstrip(b"\xff")
    fw += b"\xff" * (-len(fw) % 4)
    if not fw:
        raise Refused("The image has no firmware in it.")
    if not allow_no_command and not has_update_command(img):
        raise Refused("This firmware has no update command, so after installing it you could not update the dryer "
                      "wirelessly again. Add it with update_command.py (or use --allow-no-command if you mean it).")

    if version is None:
        version = version_text(img)
    if len(version) > 23 or any(not 32 <= ord(c) < 127 for c in version):
        raise Refused("The version text must be at most 23 plain characters.")
    rec_ver = 0                      # "the file script writes them as 0" (update-format.md)
    header = struct.pack("<4sHH12sIII24sBBH", b"FPUP", 1, 64, uid, len(fw), crc(fw), page0_want,
                         version.encode(), rec_ver, relearn, 0)
    return header + struct.pack("<I", crc(header)) + fw


def main(argv=None):
    ap = argparse.ArgumentParser(description="Make a wireless update file from a finished 128 KB image.")
    ap.add_argument("image")
    ap.add_argument("out")
    ap.add_argument("--board-id-file", required=True, help="board_id.bin, saved by dryer.py backup")
    ap.add_argument("--version", help="version text, at most 23 characters")
    ap.add_argument("--relearn", choices=("left", "right", "both"), help="which heater needs a new learning run")
    ap.add_argument("--factory", help="factory backup to compare the first page with")
    ap.add_argument("--allow-no-command", action="store_true")
    a = ap.parse_args(argv)
    try:
        if os.path.abspath(a.out) == os.path.abspath(a.image):
            raise Refused("The output file is the image itself.")
        with open(a.image, "rb") as f:
            img = f.read()
        with open(a.board_id_file, "rb") as f:
            uid = board_id(f.read())
        with open(os.path.join(HERE, "updater.bin"), "rb") as f:
            updater = f.read()
        want, source = factory_page(a.image, a.factory)
        out = make(img, uid, updater, want, a.version,
                   {None: 0, "left": 1, "right": 2, "both": 3}[a.relearn], a.allow_no_command)
        with open(a.out, "wb") as f:
            f.write(out)
    except Refused as e:
        print("Not made: %s" % e, file=sys.stderr)
        return 1
    except OSError as e:
        print("Not made: %s: %s" % (e.filename, e.strerror), file=sys.stderr)
        return 1
    print("%s: %d bytes of firmware, version \"%s\", for board %s" %
          (a.out, len(out) - 64, out[32:56].split(b"\0")[0].decode(), uid.hex().upper()))
    print("First page compared with %s." % source)
    if at(img, DATA_PAGES, 4) == b"5HLL":
        print("Note: this image carries learned heater lines. They are not part of the file; "
              "the dryer keeps the ones it has.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
