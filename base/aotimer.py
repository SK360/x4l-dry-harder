# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Recognize and remove Faux Pi's separate Always On timer, so a dryer that has it can still be backed up.

Our own builds have the timer inside the on-screen calibration (oscal_build.py) instead."""
CODE_OFF = 0x07400
CODE = bytes.fromhex(
    "10b5fef7e5fd41f60014c2f200040020206010bd10b541f60014c2f20004a078401ca070002104f10002505c00281fd0"
    "40f24b73c2f200030b4403eb81031b7840f24870c2f20000007800280cbf5a20c220834202d90020505409e040f24053"
    "c2f200034af20030c0f2020043f82100491c0229d7dbbde81040fdf72bbb41f6001cc2f2000c40f2cc41c2f200010978"
    "002918bf01210cf10002525c002a26d070b440f29e43c2f2000347f2e855c0f600059cf8026006f0080600215a5c05f1"
    "0804645c22ea0402022908bf22f01002042908bf22f01002002e01d16c5c224301f102040255491c0729e7db70bcfbf7"
    "3ebdf0b5fef74efb054641f60014c2f2000440f2cc40c2f200000678002e18bf012604f10007b95d40f24052c2f20002"
    "02eb860240f24b73c2f20003334403eb86031b7840f24870c2f20000007800280cbf5a20c22083428cbf01230023022d"
    "02d0042d16d041e0002907d00020b8554af20030c0f20200106037e010684af20031c0f20201884230d3002b2ed10120"
    "b8551ee0002907d00020b8554af20030c0f20200106014e0106800281ed1002b1cd10120b8554af20030c0f202001060"
    "40f24d70c2f20000304400eb86006021017040f23650c2f200000121017040f21000c2f2000000210160f0bdbde8f040"
    "2de9f05ffdf790bf4040b06f52400000e0efefefefef0f00"
    )
HOOKS = {
    0x02218: (bytes.fromhex('00f0a9be'), bytes.fromhex('05f031b9')),
    0x04608: (bytes.fromhex('01f0e2fc'), bytes.fromhex('02f0fafe')),
    0x04752: (bytes.fromhex('00f0bff9'), bytes.fromhex('02f05ffe')),
    0x05504: (bytes.fromhex('2de9f05f'), bytes.fromhex('01f0f5bf')),
}
# Earlier versions of this patch (code, hooks), still recognized and removed when backing up
LEGACY = [
    (bytes.fromhex("10b5fef7e5fd41f60014c2f200040020206010bd10b541f60014c2f20004a078401ca070002104f10002505c00281fd040f24b73c2f200030b4403eb81031b7840f24870c2f20000007800280cbf5a20c220834202d90020505409e040f24053c2f200034af20030c0f2020043f82100491c0229d7dbbde81040fdf72bbb41f6001cc2f2000c40f2cc41c2f200010978002918bf01210cf10002525c002a26d070b440f29f43c2f2000347f2e855c0f600059cf8026006f0080600215a5c05f10804645c22ea0402012908bf22f01002032908bf22f01002002e01d16c5c224301f102040255491c0729e7db70bcfbf73ebdf0b5fef74efb054641f60014c2f2000440f2cc40c2f200000678002e18bf012604f10007b95d40f24052c2f2000202eb860240f24b73c2f20003334403eb86031b7840f24870c2f20000007800280cbf5a20c22083428cbf01230023022d02d0042d16d041e0002907d00020b8554af20030c0f20200106037e010684af20031c0f20201884230d3002b2ed10120b8551ee0002907d00020b8554af20030c0f20200106014e0106800281ed1002b1cd10120b8554af20030c0f20200106040f24d70c2f20000304400eb86006021017040f23650c2f200000121017040f21000c2f2000000210160f0bdbde8f0402de9f05ffdf790bf4050a07f42400000e0efefefefef0f00"),
     {0x02218: (bytes.fromhex('00f0a9be'), bytes.fromhex('05f031b9')), 0x04608: (bytes.fromhex('01f0e2fc'), bytes.fromhex('02f0fafe')), 0x04752: (bytes.fromhex('00f0bff9'), bytes.fromhex('02f05ffe')), 0x05504: (bytes.fromhex('2de9f05f'), bytes.fromhex('01f0f5bf'))}),
]


def _match(buf):
    """The (code, hooks) version this image carries, or None."""
    for code, hooks in [(CODE, HOOKS)] + LEGACY:
        if bytes(buf[CODE_OFF:CODE_OFF + len(code)]) == code and \
                all(bytes(buf[o:o + 4]) == new for o, (old, new) in hooks.items()):
            return code, hooks
    return None


def is_patched(buf):
    return _match(buf) is not None


def strip(buf):
    """Remove the timer from a bytearray."""
    m = _match(buf)
    if m:
        code, hooks = m
        for o, (old, new) in hooks.items():
            buf[o:o + 4] = old
        buf[CODE_OFF:CODE_OFF + len(code)] = b"\xff" * len(code)
