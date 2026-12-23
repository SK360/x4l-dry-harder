# X4L: Dry Harder - MIT license (see LICENSE)
"""Recognize images built by X4L: Dry Harder (status output, serial commands, heater limit, updater).

They replace some of the on-screen calibration's own hooks, so oscal.is_patched() alone doesn't
see that build underneath. Use these on copies in memory: undoing also blanks the learned lines."""

# File offset -> bytes of the on-screen calibration build, before our changes
OUR_SITES = {
    0x0D88: "03490246", 0x0E1C: "03490246",   # heater output, left / right
    0x4602: "c3a0",                           # pointer to the boot line
    0x4722: "fcf745fd",                       # 1 s tick: fan countdown
    0x4726: "fff793fc", 0x4752: "02f0d9fd",   # 1 s and 100 ms ticks
    0x4DE4: "002804bf", 0x5B94: "2de9f04f",   # settings save, key scan
    0x49EC: "00f0faf9", 0x4A46: "00f0cdf9",   # material screen: its save calls, right / left
    0x76D8: "fbf749bc",                       # end of the calibration's screen hook
}
BOOT_LINE = b"Nov 14 2025\0Software version: V%d.%d.%d, Date:%s\r\n\0"
OUR_SPACE = ((0x7C00, 0x7E00), (0x8000, 0x1DDD0), (0x1DDF4, 0x1F000))


def undo_dry_harder(buf):
    """Take our changes off a bytearray, in place. True if there were any."""
    if bytes(buf[0x4726:0x472A]).hex() == OUR_SITES[0x4726]:
        return False
    for off, original in OUR_SITES.items():
        original = bytes.fromhex(original)
        buf[off:off + len(original)] = original
    buf[0x4904:0x4904 + len(BOOT_LINE)] = BOOT_LINE
    buf[0x0004:0x0008] = bytes.fromhex("41020008")      # factory start address
    for a, e in OUR_SPACE:
        buf[a:e] = b"\xff" * (e - a)
    return True


def without_dry_harder(data):
    """A copy of an image with our changes taken off."""
    buf = bytearray(data)
    undo_dry_harder(buf)
    return buf
