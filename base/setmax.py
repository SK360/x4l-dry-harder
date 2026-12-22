# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Maximum temperature: changes the 90 C base image's eight limit bytes to 95 or 100 C."""
CHOICES = (90, 95, 100)
# Faux Pi betas offered 105 C. Still recognized on a dryer.
RETIRED = (105,)
C_SITES = (0x1096, 0x10AC, 0x531C, 0x53F0, 0x5402)  # setting clamp L/R, menu max (C)
F_SITES = (0x531E, 0x5332, 0x53BC)                  # menu max (F)
BASE_C, BASE_F = 90, 185                            # the 90 C base image


def f_limit(max_c):
    """F-mode menu maximum: 5 C below the C maximum, as in the 90 C build (185 F)."""
    return round((max_c - 5) * 9 / 5 + 32)


def known_values():
    """(C bytes, F bytes) any maximum choice can leave on a dryer."""
    allc = tuple(CHOICES) + RETIRED
    return allc, tuple(f_limit(c) for c in allc)


def current_max(buf):
    vals = {buf[o] for o in C_SITES}
    return vals.pop() if len(vals) == 1 else None


def apply(buf, max_c):
    if max_c not in CHOICES:
        raise SystemExit(f"  [X] Maximum must be one of {', '.join(map(str, CHOICES))}.")
    for o in C_SITES:
        if buf[o] != BASE_C:
            raise SystemExit(f"  [X] Unexpected byte at 0x{o:04X}: not the 90 C base image. Nothing was changed.")
    for o in F_SITES:
        if buf[o] != BASE_F:
            raise SystemExit(f"  [X] Unexpected byte at 0x{o:04X}: not the 90 C base image. Nothing was changed.")
    for o in C_SITES:
        buf[o] = max_c
    for o in F_SITES:
        buf[o] = f_limit(max_c)
    return buf
