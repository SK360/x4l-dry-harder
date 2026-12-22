# X4L: Dry Harder - MIT license (see LICENSE)
"""Assembled and compiled code, kept in compiled.json, so installing needs no assembler or compiler.

Each result is stored under a hash of everything that made it (source, address, options). Change the source
and the hash no longer matches: then keystone or clang runs as usual. "python build.py --recompile" throws the
stored results away and makes them all again; run it after changing assembly or C."""
import base64, hashlib, json, os
FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'compiled.json')
READY = {}
if os.path.exists(FILE):
    with open(FILE, encoding='ascii') as f: READY = json.load(f)
USED = set()                    # what this run needed

def get(source, make):
    """make() once per source; source is anything whose repr() says all that matters."""
    key = hashlib.sha256(repr(source).encode()).hexdigest()[:20]; USED.add(key)
    if key not in READY: READY[key] = base64.b64encode(make()).decode()
    return base64.b64decode(READY[key])

def asm(text, base):
    """Thumb-2 source -> bytes at an address."""
    def make():
        from keystone import Ks, KS_ARCH_ARM, KS_MODE_THUMB
        return bytes(Ks(KS_ARCH_ARM, KS_MODE_THUMB).asm(text, base)[0])
    return get(('thumb', base, text), make)

def forget(): READY.clear(); USED.clear()

def save():
    with open(FILE, 'w', encoding='ascii', newline='\n') as f:
        json.dump({k: READY[k] for k in sorted(USED)}, f, indent=0); f.write('\n')
    return len(USED)
