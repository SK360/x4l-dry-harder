# X4L: Dry Harder - MIT license (see LICENSE)
"""Picking a material preset also sets the drying time.

The factory's material screen (0x0800498C) sets the preset's temperature, then saves the settings, once per
key press that changes the material. Its two save calls (right, left) go through the routine here first. The M
command uses the same screen, so it sets the time too. Added by dryer_control.apply().

While the chamber is drying only the temperature changes, as before: the time left, the saved time and
Always On stay. Otherwise the time becomes the preset's and Always On ends."""
import os, struct, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build  # noqa: E402,F401  (finds our other folders)
import compiled
import oscal_build as ob

#         PLA ABS PETG PET PC ASA PA PA-CF TPU
HOURS = (8, 8, 8, 12, 8, 8, 12, 12, 8)
CODE  = 0x08007D80
TABLE = 0x08007DF0               # 9 bytes, half hours
END   = 0x08007E00
SITES = (0x080049EC, 0x08004A46)  # the screen's save calls: right, left
SAVE  = 0x08004DE4               # factory: save the settings record (r0)
SEL   = 0x200004CC               # selected chamber
RUN   = 0x20000550               # per chamber: 0 = not drying
CNT   = 0x20000540               # uint32 x2, seconds left
AOF   = ob.CS + ob.S_AO          # per chamber: Always On

m32 = ob.m32
# In: r0 = settings record (+4/+9 material, +5/+10 time in half hours). Uses r1-r3 and r12 only.
ASM = f"""
preset_hours:
    {m32('r1', SEL)}    ldrb r1, [r1]
    cmp r1, #0
    it ne
    movne r1, #1
    {m32('r2', RUN)}    ldrb r2, [r2, r1]
    cmp r2, #0
    bne ph_save
    add r2, r0, r1
    add r2, r2, r1, lsl #2
    ldrb r3, [r2, #4]
    {m32('r12', TABLE - 1)}    ldrb r3, [r12, r3]
    strb r3, [r2, #5]
    movw r2, #1800
    mul r3, r3, r2
    {m32('r2', CNT)}    str r3, [r2, r1, lsl #2]
    {m32('r2', AOF)}    movs r3, #0
    strb r3, [r2, r1]
ph_save:
    b.w #0x{SAVE:08x}
"""

def apply(img):
    img = bytearray(img)
    code = ob.fix_abs_branches(compiled.asm(ASM, CODE), CODE, ASM)
    table = bytes(int(h * 2) for h in HOURS)
    assert len(table) == 9 and all(1 <= t <= 96 for t in table) and len(code) <= TABLE - CODE, len(code)
    o, t, e = (a - 0x08000000 for a in (CODE, TABLE, END))
    assert all(x == 0xFF for x in img[o:e]), "0x08007D80 not blank"
    img[o:o + len(code)] = code; img[t:t + 9] = table
    for site in SITES:
        a = site - 0x08000000
        assert bytes(img[a:a + 4]) == ob.enc_branch(site, SAVE, True), (hex(site), img[a:a + 4].hex())
        img[a:a + 4] = ob.enc_branch(site, CODE, True)
    return bytes(img)

if __name__ == '__main__':
    import verify_asm
    code = ob.fix_abs_branches(compiled.asm(ASM, CODE), CODE, ASM)
    print(len(code), 'bytes of code, branch errors:', verify_asm.check(ASM, CODE)[0])
