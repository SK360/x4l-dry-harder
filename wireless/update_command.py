# X4L: Dry Harder - MIT license (see LICENSE)
"""python update_command.py IN.bin OUT.bin    adds the update command to a finished image

The image must have been built by the dryer_control.py next door, with the heater limit. It is built
again here and compared, so a different version is refused. Hooks (three branches) and new code after
the end of the firmware; nothing else changes."""
import os, struct, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build  # noqa: E402,F401  (finds our other folders)
import build_updater as bu, dryer_control as uc
import compiled
FLASH, MAIN_END = 0x08000000, 0x0800C000
NAME, TAG = b'FauxPi ', b'+wl1'     # TAG: our version, shown at the end of the version text

def find(img):
    """Addresses in the image's command code, after checking it is exactly this source's."""
    maxc = uc.image_maxc(img); learn = b'+hl4' in img
    try:
        uc.set_learn(learn)
        code, labels, asm = uc.assemble(maxc, True)
        o = uc.CODE - FLASH
        assert img[o:o + len(code)] == code, "not built by this dryer_control.py"
        call = "    bl cmd_line\nrp_done:"
        assert asm.count(call) == 1
        names = ('cmd_ui', 'rp_call', 'cmd_line', 'reply')
        asm = asm.replace(call, "rp_call:\n" + call) + "\n.align 2\n" + "".join(f".word {n}\n" for n in names)
        full = compiled.asm(asm, uc.CODE)
        at = {n: v & ~1 for n, v in zip(names, struct.unpack('<4I', full[-16:]))}
    finally: uc.set_learn(False)
    assert at['cmd_ui'] == labels['cmd_ui']
    return at, learn

def defines(at, learn):
    return dict(UI_TICK=at['cmd_ui'], CMD_LINE=at['cmd_line'], REPLY=at['reply'], LINE=uc.LINE, RUN=uc.RUN,
                MENU=uc.MENU, CALST=uc.CALST, HEAT_T=uc.HEAT_T, HL5=uc.HL5, LEARN=int(learn),
                PRINTF=uc.PRINTF, VERSION=uc.VER_AT + len(NAME))

def compile_c(base, d):
    with tempfile.TemporaryDirectory() as t:
        o = os.path.join(t, 'update_command.o')
        subprocess.run(['clang', *bu.FLAGS, *(f'-D{k}={v:#x}u' for k, v in d.items()), '-c',
                        os.path.join(HERE, 'update_command.c'), '-o', o], check=True)
        return bu.link(o, base)

def compile_at(base, at, learn):
    d = defines(at, learn)
    with open(os.path.join(HERE, 'update_command.c'), 'rb') as f: src = f.read().replace(b'\r\n', b'\n')
    return compiled.get(('clang', base, sorted(d.items()), bu.FLAGS, src), lambda: compile_c(base, d))

def tagged(line):
    """The startup line with TAG at its end. It has one spare byte, so "+stat" (always there) makes room."""
    text = line.rstrip(b'\0')
    assert text.startswith(NAME) and text.endswith(b'\r\n') and text.count(b'+stat') == 1, text
    text = text[:-2].replace(b'+stat', b'') + TAG + b'\r\n\0'
    assert len(text) <= len(line), "the version text is too long"
    return text.ljust(len(line), b'\0')

def add_command(image):
    img = bytearray(image); at, learn = find(bytes(img))
    end = MAIN_END - FLASH
    assert set(img[end:0x1E800]) == {0xFF}, "the space for updates isn't blank"
    while img[end - 1] == 0xFF: end -= 1
    base = FLASH + (end + 0xFF & ~0xFF)
    code = compile_at(base, at, learn)
    code += b'\xff' * (-len(code) % 4)
    assert base + len(code) <= MAIN_END, "no room"
    o = base - FLASH
    assert set(img[o:o + len(code)]) == {0xFF}
    img[o:o + len(code)] = code
    tick, command, seen = (v & ~1 for v in struct.unpack_from('<3I', code))
    enc = uc.ob.enc_branch
    for site, old, new in ((uc.UI_HOOK, enc(uc.UI_HOOK, at['cmd_ui'], True), enc(uc.UI_HOOK, tick, True)),
                           (at['rp_call'], enc(at['rp_call'], at['cmd_line'], True), enc(at['rp_call'], command, True)),
                           (at['reply'], bytes.fromhex('10b50b46'), enc(at['reply'], seen, False))):
        a = site - FLASH
        assert img[a:a + 4] == old, (hex(site), img[a:a + 4].hex())
        img[a:a + 4] = new
    v = uc.VER_AT - FLASH; n = len(uc.VER_ORIG)
    img[v:v + n] = tagged(bytes(img[v:v + n]))
    return bytes(img)

if __name__ == '__main__':
    src = open(sys.argv[1], 'rb').read(); out = add_command(src); open(sys.argv[2], 'wb').write(out)
    d = [i for i in range(len(src)) if src[i] != out[i]]
    print(f"{sys.argv[2]}: update command added, {len(d)} bytes changed, firmware now ends at {FLASH + max(d):#x}")
