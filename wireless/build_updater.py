# X4L: Dry Harder - MIT license (see LICENSE)
"""python build_updater.py            builds updater.bin from updater.c (needs clang and pyelftools)

add_updater(image, updater) puts it into a whole-chip image: the updater at 0x08018000 and the start
address in the first page. Nothing else changes."""
import hashlib, os, struct, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
BASE, SIZE, START_AT, FACTORY_START = 0x08018000, 0x2000, 4, 0x08000241
FLAGS = ('-target thumbv7em-none-eabi -mcpu=cortex-m4 -mfloat-abi=soft -std=c11 -Os -ffreestanding -fno-builtin '
         '-fno-jump-tables -fno-unwind-tables -fno-asynchronous-unwind-tables -fno-stack-protector -fno-pic '
         '-ffunction-sections -Wall -Wextra -Werror -Wno-pointer-to-int-cast -Wno-int-to-pointer-cast').split()

def link(path, base=BASE):
    """Lays out the object file's code and constants at base and applies its relocations."""
    from elftools.elf.elffile import ELFFile
    with open(path, 'rb') as f:
        elf = ELFFile(f); at, out = {}, bytearray(); secs = list(elf.iter_sections())
        for s in secs:
            assert not (s['sh_flags'] & 1 and s['sh_size'] and not s.name.startswith('.vectors')), f"variables in {s.name}"
        keep = [i for i, s in enumerate(secs) if s['sh_flags'] & 2 and s['sh_size'] and 'ARM.exidx' not in s.name]
        keep.sort(key=lambda i: secs[i].name != '.vectors')
        assert secs[keep[0]].name == '.vectors'
        for i in keep:
            while len(out) % max(4, secs[i]['sh_addralign']): out.append(0xFF)
            at[i] = len(out); out += secs[i].data()
        syms = elf.get_section_by_name('.symtab')
        for rs in secs:
            if rs['sh_type'] not in ('SHT_REL', 'SHT_RELA') or rs['sh_info'] not in at: continue
            assert rs['sh_type'] == 'SHT_REL'
            for r in rs.iter_relocations():
                y = syms.get_symbol(r['r_info_sym']); t = r['r_info_type']
                assert y['st_shndx'] in at, f"undefined: {y.name}"
                func = y['st_info']['type'] == 'STT_FUNC'
                target = base + at[y['st_shndx']] + (y['st_value'] & ~1 if func else y['st_value'])
                o = at[rs['sh_info']] + r['r_offset']; pc = base + o
                if t == 2:                                          # R_ARM_ABS32
                    v = struct.unpack_from('<I', out, o)[0] + target
                    struct.pack_into('<I', out, o, (v | func) & 0xFFFFFFFF)
                elif t in (10, 30):                                 # R_ARM_THM_CALL / THM_JUMP24
                    h, l = struct.unpack_from('<2H', out, o)
                    s = h >> 10 & 1; i1 = 1 ^ (l >> 13 & 1) ^ s; i2 = 1 ^ (l >> 11 & 1) ^ s
                    a = (s << 24 | i1 << 23 | i2 << 22 | (h & 0x3FF) << 12 | (l & 0x7FF) << 1) - (s << 25)
                    v = target + a - pc
                    assert -(1 << 24) <= v < 1 << 24 and not v & 1
                    s = v >> 24 & 1; j1 = 1 ^ (v >> 23 & 1) ^ s; j2 = 1 ^ (v >> 22 & 1) ^ s
                    struct.pack_into('<2H', out, o, h & 0xF800 | s << 10 | v >> 12 & 0x3FF,
                                     l & 0xD000 | j1 << 13 | j2 << 11 | v >> 1 & 0x7FF)
                elif t in (47, 48):                                 # R_ARM_THM_MOVW_ABS_NC / MOVT_ABS
                    h, l = struct.unpack_from('<2H', out, o)
                    a = (h & 0xF) << 12 | (h >> 10 & 1) << 11 | (l >> 12 & 7) << 8 | l & 0xFF
                    a = a - 0x10000 if a & 0x8000 else a
                    v = target + a
                    v = (v | func) & 0xFFFF if t == 47 else v >> 16 & 0xFFFF
                    struct.pack_into('<2H', out, o, h & 0xFBF0 | v >> 12 | (v >> 11 & 1) << 10,
                                     l & 0x8F00 | (v >> 8 & 7) << 12 | v & 0xFF)
                else: raise AssertionError(f"relocation type {t} not handled")
    return bytes(out)

def build():
    with tempfile.TemporaryDirectory() as t:
        o = os.path.join(t, 'updater.o')
        subprocess.run(['clang', *FLAGS, '-c', os.path.join(HERE, 'updater.c'), '-o', o], check=True)
        code = link(o)
    assert len(code) <= SIZE, len(code)
    return code

def add_updater(image, updater):
    img = bytearray(image); o = BASE - 0x08000000
    assert len(img) == 0x20000 and struct.unpack_from('<I', img, START_AT)[0] == FACTORY_START, "not a plain image"
    assert all(b == 0xFF for b in img[0xC000:0x1E800]), "the space for updates isn't blank"
    img[o:o + len(updater)] = updater
    img[START_AT:START_AT + 4] = updater[4:8]
    return bytes(img)

if __name__ == '__main__':
    b = build(); open(os.path.join(HERE, 'updater.bin'), 'wb').write(b)
    print(f"updater.bin: {len(b)} of {SIZE} bytes, start {struct.unpack_from('<I', b, 4)[0]:#x}, sha256 {hashlib.sha256(b).hexdigest()}")
