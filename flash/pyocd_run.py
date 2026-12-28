# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""Run pyOCD exactly like `python -m pyocd`, minus two harmless messages.

While it connects, pyOCD loads the chip's register description (an SVD file
from the GigaDevice pack) in a background thread named "load-svd". The
GD32F30x pack's SVD has a malformed first line, so that thread prints a long
"xml.etree.ElementTree.ParseError" traceback. pyOCD only uses the SVD to name
registers in a debugger; connecting, reading and flashing don't need it.

It also warns "Invalid coresight component, cidr=0x0" on every connection: one entry
in the chip's list of debug parts reads as empty. pyOCD skips it and carries on.

This wrapper hides that traceback (exceptions in the "load-svd" thread) and that
one warning, and leaves every other message and error untouched.

Usage: python -I flash/pyocd_run.py <pyocd arguments>
"""
import logging
import sys
import threading

_default_hook = threading.excepthook


def _hook(args):
    if args.thread is not None and args.thread.name == "load-svd":
        return
    _default_hook(args)


threading.excepthook = _hook
logging.getLogger("pyocd.coresight.rom_table").addFilter(
    lambda record: record.getMessage() != "Invalid coresight component, cidr=0x0")

if __name__ == "__main__":
    import os
    mock = os.environ.get("DRYER_FAKE_STLINK")
    if mock:
        # Automated tests only (tests/test_dryer.py): a fake ST-Link and chip stand in for
        # pyOCD. Never set on a real user's computer.
        import runpy
        runpy.run_path(mock, run_name="__main__")
    else:
        from pyocd.__main__ import main
        main()
