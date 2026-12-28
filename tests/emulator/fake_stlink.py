# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""A fake ST-Link and chip for tests/test_dryer.py.

flash/pyocd_run.py runs this instead of pyOCD when DRYER_FAKE_STLINK points
here. It answers the few pyOCD commands dryer.py uses, so every step's
messages and safety checks can be tested on machines with no dryer.

DRYER_FAKE_SCENARIO:
  noprobe   no ST-Link plugged in
  nochip    ST-Link found, but the chip doesn't answer (Get IDCODE error)
  ok        ST-Link and chip answer. The chip's flash holds a made-up image
            (NOT Creality's firmware), so backup must refuse it.
  badwrite  like ok, but every write changes one byte (verify must catch it)
  slowonly  like ok, but every connection faster than 500 kHz fails with a
            memory transfer error (long or loose wires), to test the
            automatic step down to a slower SWD clock.

It also starts a "load-svd" thread that fails with the same ParseError the
real GigaDevice pack causes, and logs the coresight warning the real chip causes,
to prove flash/pyocd_run.py hides both. A second warning must still show.
"""
import logging
import os
import shlex
import sys
import threading
import xml.etree.ElementTree as ET

FLASH_START, FLASH_BYTES = 0x08000000, 128 * 1024
UID_BLOCK = 0x1FFFF7E0
scenario = os.environ.get("DRYER_FAKE_SCENARIO", "ok")
mem_path = os.environ.get("DRYER_FAKE_MEM") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "mock_flash.bin")


def flash_image():
    if not os.path.exists(mem_path):
        img = bytearray(b"\xff" * FLASH_BYTES)
        img[0:8] = (0x20001000).to_bytes(4, "little") + (0x08000101).to_bytes(4, "little")
        img[0x100:0x120] = b"FAKE CHIP - THIS IS NOT FIRMWARE"
        with open(mem_path, "wb") as f:
            f.write(img)
    return bytearray(open(mem_path, "rb").read())


def svd_noise():
    def bad():
        ET.fromstring(" <?xml version='1.0'?><device/>")   # "not at start of entity"
    t = threading.Thread(target=bad, name="load-svd")
    t.start()
    t.join()
    log = logging.getLogger("pyocd.coresight.rom_table")
    log.warning("Invalid coresight component, cidr=0x%x", 0)
    log.warning("Invalid coresight component, cidr=0x%x", 0x123)


def no_chip():
    print("0000471 E STLink error (9): Get IDCODE error [dap]", file=sys.stderr)
    print("0000471 E Error while initing target: Target not detected. [commander]", file=sys.stderr)
    sys.exit(1)


def main(argv):
    if not argv or argv[0] == "--version":
        print("0.36.0 (fake)")
        return 0
    if argv[0] == "list":
        if scenario == "noprobe":
            print("No available debug probes are connected")
        else:
            print("  #   Probe/Board         Unique ID   Target")
            print("-------------------------------------------------")
            print("  0   STM32 STLink (mock) MOCK000001  n/a")
        return 0
    if scenario == "noprobe":
        print("No connected debug probes")      # what real pyOCD says for cmd/flash -W
        return 3
    svd_noise()
    if scenario == "nochip":
        no_chip()
    if argv[0] == "cmd":
        khz = next((int(argv[i + 1].rstrip("kK")) for i, a in enumerate(argv[:-1]) if a == "-f"), 1000)
        if scenario == "slowonly" and khz > 500:
            print("Error: memory transfer failed")
            return 2
        cmds = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "-c"]
        for c in cmds:
            parts = shlex.split(c)
            if parts[0] == "status":
                print("Core 0 status: Halted")
            elif parts[0] == "reset":
                pass
            elif parts[0] == "load":
                data = open(parts[1], "rb").read()
                off = int(parts[-1], 0) - FLASH_START
                img = flash_image()
                img[off:off + len(data)] = data
                if scenario == "badwrite":
                    img[off + 0x1234] ^= 0x01
                with open(mem_path, "wb") as f:
                    f.write(img)
                print(f"[====================] 100% (mock loaded {len(data)} bytes)")
            elif parts[0] == "savemem":
                addr, size, out = int(parts[1], 0), int(parts[2], 0), parts[3]
                if addr == UID_BLOCK:
                    data = (128).to_bytes(2, "little") + (64).to_bytes(2, "little") + b"\0" * 4 + bytes(range(0x30, 0x3C))
                else:
                    img = flash_image()
                    off = addr - FLASH_START
                    data = bytes(img[off:off + size])
                with open(out, "wb") as f:
                    f.write(data[:size].ljust(size, b"\xff"))
            else:
                print(f"mock: unsupported command {c!r}", file=sys.stderr)
                return 1
        return 0
    if argv[0] == "flash":
        path = argv[-1]
        data = open(path, "rb").read()
        img = flash_image()
        img[:len(data)] = data
        with open(mem_path, "wb") as f:
            f.write(img)
        print(f"[====================] 100% (mock wrote {len(data)} bytes)")
        return 0
    print(f"mock: unsupported pyocd arguments {argv!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
