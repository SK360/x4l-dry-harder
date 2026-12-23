# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Recognize a dryer's firmware, get the factory firmware back out of it, and make the 90 C base image.

No firmware is stored in this project. The factory firmware is recognized by SHA-256 checksums, and
every byte the base image changes is listed in PATCHES below."""
import hashlib
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import percal  # noqa: E402
import aotimer  # noqa: E402
import oscal  # noqa: E402
import setmax  # noqa: E402
import undo  # noqa: E402

SIZE = 128 * 1024

# Checksums of the known factory firmware (Space Pi X4 Lite, 75 C version).
STOCK_SHA = "eaf47944c9102b2e1ff658e3824a0d5f3b94e74d69927b4cb3a9d7d6a2aff69e"     # whole 128 KB
FACTORY_CODE_SHA = "14ea7ea1d1ebf34789138bc4e2ec97086e5fe9a3cfba64bc360034b4a4ad027d"  # code areas
BASE_CODE_SHA = "fb5c307fe56010dd7fbcd7d0b0e76064850c4eb0187d580a43f986898410a086"      # after PATCHES

# Areas that hold data, not program code, so they may differ between units:
#  - 0x1DDD0-0x1DDF3: 36 bytes nothing in the code points to
#  - 0x1F800-end:     the page where the dryer saves your settings (temps/times + checksum)
DATA_AREAS = [(0x1DDD0, 0x1DDF4), (0x1F800, SIZE)]

SENSOR_C_ADDR = 0x0A94                       # float32 sensor offset, factory 50.0
SENSOR_C_FACTORY = struct.pack("<f", 50.0)   # 00 00 48 42

# ---------------------------------------------------------------------------------
# PATCHES: offset -> (factory byte, our byte, other bytes known from older mods)
# Every site was traced by disassembly in Faux Pi; notes give the instruction.
# "Older" values are only used to recognize a dryer that already has a mod on it.
# ---------------------------------------------------------------------------------
PATCHES = {
    # Maximum setting 75 -> 90 C (both chambers, and the menu)
    0x1096: (0x4B, 0x5A, ()),        # movs r5,#75 -> #90    setting clamp max, left
    0x10AC: (0x4B, 0x5A, ()),        # cmp  r2,#75 -> #90    setting clamp max, right
    0x531C: (0x4B, 0x5A, ()),        # movs r2,#75 -> #90    menu max (C)
    0x53F0: (0x4B, 0x5A, ()),        # cmp  r0,#75 -> #90    menu max (C)
    0x5402: (0x4B, 0x5A, ()),        # cmp  r0,#75 -> #90    menu max (C)
    0x531E: (0xA7, 0xB9, ()),        # movs r1,#167 -> #185  menu max (F)
    0x5332: (0xA7, 0xB9, ()),        # cmp  r0,#167 -> #185  menu max (F)
    0x53BC: (0xA7, 0xB9, ()),        # cmp  r0,#167 -> #185  menu max (F)
    # Minimum setting 45 -> 40 C (older mods used 1 C; below ~40 C the heater-fault check trips)
    0x1090: (0x2D, 0x28, (0x01,)),   # movs r4,#45 -> #40    setting clamp min, left
    0x10A4: (0x2D, 0x28, (0x01,)),   # cmp  r2,#45 -> #40    setting clamp min, right
    0x1460: (0x2D, 0x28, (0x01,)),   # cmp  r1,#45 -> #40    heating lower bound, left
    0x14C8: (0x2D, 0x28, (0x01,)),   # cmp  r0,#45 -> #40    heating lower bound, right
    0x536A: (0x2D, 0x28, (0x01,)),   # movs r2,#45 -> #40    menu min (C)
    0x5450: (0x2D, 0x28, (0x01,)),   # cmp  r0,#45 -> #40    menu min (C)
    0x5464: (0x2D, 0x28, (0x01,)),   # cmp  r0,#45 -> #40    menu min (C)
    0x536C: (0x71, 0x68, ()),        # movs r1,#113 -> #104  menu min (F)
    0x5380: (0x71, 0x68, ()),        # cmp  r0,#113 -> #104  menu min (F)
    0x5416: (0x71, 0x68, ()),        # cmp  r0,#113 -> #104  menu min (F)
    # Heater-fault (E2 "PTC fault") threshold 45.0 -> 35.0 C
    0x2E5E: (0xE1, 0xAF, ()),        # cmp.w r1,#450 -> #350 (C x 10)
    # Filament presets (temperature only). Table at 0x69CE, 9 entries of
    # 7 bytes: 6 display segments + temperature (C). Chosen from manufacturers' drying figures.
    # The third value is what version 1.0 and Faux Pi used, so those dryers are still recognized.
    0x69DB: (0x4B, 0x46, ()),        # ABS   75 -> 70 C
    0x69E2: (0x41, 0x41, (0x3C,)),   # PETG  65, as the factory (1.0 used 60)
    0x69F0: (0x4B, 0x50, ()),        # PC    75 -> 80 C
    0x69FE: (0x4B, 0x55, ()),        # PA    75 -> 85 C
    0x6A05: (0x4B, 0x5A, (0x55,)),   # PA-CF 75 -> 90 C
    0x6A0C: (0x3C, 0x46, (0x41,)),   # TPU   60 -> 70 C
    #       PLA 50, PET 75, ASA 75: unchanged
    # Kept at factory (older mods changed these right-chamber-only bytes)
    0x0FA7: (0xD0, 0xD0, (0xE0,)),   # beq (factory) / b  (older mods)
    0x14EC: (0xFD, 0xFD, (0x3D, 0x20)),
    0x14ED: (0xBE, 0xBE, (0xBF,)),
    0x1512: (0xEA, 0xEA, (0x2A, 0x0D)),
    0x1513: (0xBE, 0xBE, (0xBF,)),
}
# setmax.py can raise the maximum above 90 C. Recognize every choice it can leave on a
# dryer, so the factory image can still be rebuilt from it.
_C_EXTRA, _F_EXTRA = setmax.known_values()
for _o in setmax.C_SITES:
    _f, _k, _old = PATCHES[_o]
    PATCHES[_o] = (_f, _k, _old + tuple(v for v in _C_EXTRA if v != _k))
for _o in setmax.F_SITES:
    _f, _k, _old = PATCHES[_o]
    PATCHES[_o] = (_f, _k, _old + tuple(v for v in _F_EXTRA if v != _k))
# Older mods also left an unused 24-byte routine in blank flash here. We don't
# use it; it's recognized by checksum only and erased back to blank (FF).
OLD_HELPER = (0x6E78, 0x6E90, "9cc4f0af673de1478c5874b90878eecf078b15ad8f80ac2415c58a60879b27d1")



def sha(b):
    return hashlib.sha256(b).hexdigest()


def code_bytes(b):
    """The image with the data areas left out."""
    out, prev = bytearray(), 0
    for a, e in DATA_AREAS:
        out += b[prev:a]
        prev = e
    return bytes(out + b[prev:])


def code_sha(b):
    return sha(code_bytes(b))


def normalize(buf):
    """Undo any known mod on buf (in place): per-chamber patch, calibration, PATCHES
    sites, old helper. Returns True if anything was changed. Bytes that aren't a
    known value are left alone, so a different firmware still fails the checksum."""
    changed = False
    if oscal.is_patched(buf):
        oscal.strip(buf)
        changed = True
    if aotimer.is_patched(buf):
        aotimer.strip(buf)
        changed = True
    if percal.is_patched(buf):
        percal.strip(buf)
        changed = True
    if bytes(buf[SENSOR_C_ADDR:SENSOR_C_ADDR + 4]) != SENSOR_C_FACTORY:
        (v,) = struct.unpack("<f", bytes(buf[SENSOR_C_ADDR:SENSOR_C_ADDR + 4]))
        if 20.0 <= v <= 80.0:               # 50 - offset, offset -30..+30
            buf[SENSOR_C_ADDR:SENSOR_C_ADDR + 4] = SENSOR_C_FACTORY
            changed = True
    for off, (factory, kit, older) in PATCHES.items():
        if buf[off] != factory and buf[off] in (kit,) + older:
            buf[off] = factory
            changed = True
    a, e, h = OLD_HELPER
    if sha(bytes(buf[a:e])) == h:
        buf[a:e] = b"\xff" * (e - a)
        changed = True
    return changed


def apply_patches(buf):
    """Factory code -> 90 C base code (in place). Settings/data areas untouched."""
    for off, (factory, kit, _older) in PATCHES.items():
        assert buf[off] == factory, f"unexpected byte at 0x{off:04X}"
        buf[off] = kit
    if code_sha(bytes(buf)) != BASE_CODE_SHA:
        raise SystemExit("  [X] Internal self-check failed (patched code checksum). Nothing was saved.")
    return buf


def build_mod_from(data):
    """Any recognized dump (factory, Faux Pi, X4L: Dry Harder or the original 90 C mod) ->
    (was it modded, factory image, 90 C base image), or None if not recognized."""
    buf = bytearray(data)
    undone = undo.undo_dry_harder(buf)
    changed = normalize(buf) or undone
    if code_sha(bytes(buf)) != FACTORY_CODE_SHA:
        return None
    factory = bytes(buf)
    return changed, factory, bytes(apply_patches(buf))


def check(data):
    """What a dump of a dryer is: (status, factory image or None).

    FACTORY     exactly the known factory firmware
    SETTINGS    the same, apart from the dryer's saved settings (normal)
    MODDED      a mod we know; the factory image was rebuilt from it and its code checked
    DIFFERENT   other program code: don't flash this dryer
    UNREADABLE  wrong size or blank"""
    if len(data) != SIZE or data in (b"\xff" * SIZE, b"\x00" * SIZE):
        return "UNREADABLE", None
    result = build_mod_from(data)
    if result is None:
        return "DIFFERENT", None
    status = "MODDED" if result[0] else "FACTORY" if sha(data) == STOCK_SHA else "SETTINGS"
    return status, result[1]
