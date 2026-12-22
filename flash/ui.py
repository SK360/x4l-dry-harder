# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Color codes shared by the flashing tools."""
import os

if os.name == "nt":
    os.system("")            # turn on color codes in the Windows console

GREEN, YEL, RED, BOLD, RST = "\033[92m", "\033[93m", "\033[91m", "\033[1m", "\033[0m"
