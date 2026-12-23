# X4L: Dry Harder - MIT license (see LICENSE)
"""A chamber that is started again keeps its fan.

When a chamber stops, the factory runs its fan for 5 more seconds, counted down once a second at 0x080011B0.
Starting the chamber again in that time didn't cancel the countdown, so the fan went off with the heater on.
The once-a-second call goes through the routine here first: it clears the countdown of any chamber that is
switched on. It never turns a fan or heater on or off itself. Added by dryer_control.apply()."""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build  # noqa: E402,F401  (finds our other folders)
import compiled
import oscal_build as ob

CODE   = 0x08009A80
END    = 0x08009AC0
SITE   = 0x08004722               # main loop, once a second: bl 0x080011B0
RUNON  = 0x080011B0               # factory: count both fans down, switch each off at 0
STATE  = 0x200001BC               # pointer to the heater state; +0x58 left, +0x59 right: switched on
COUNT  = 0x20000562               # per chamber: seconds of fan left after a stop

m32 = ob.m32
ASM = f"""
fan_fix:
    {m32('r2', STATE)}    ldr r2, [r2]
    {m32('r1', COUNT)}    movs r3, #0
    ldrb r0, [r2, #0x58]
    cmp r0, #0
    it ne
    strbne r3, [r1]
    ldrb r0, [r2, #0x59]
    cmp r0, #0
    it ne
    strbne r3, [r1, #1]
    b.w #0x{RUNON:08x}
"""

def apply(img):
    img = bytearray(img)
    code = ob.fix_abs_branches(compiled.asm(ASM, CODE), CODE, ASM)
    o, e, a = CODE - 0x08000000, END - 0x08000000, SITE - 0x08000000
    assert len(code) <= e - o, len(code)
    assert all(x == 0xFF for x in img[o:e]), "0x08009A80 not blank"
    assert bytes(img[a:a + 4]) == ob.enc_branch(SITE, RUNON, True), img[a:a + 4].hex()
    img[o:o + len(code)] = code
    img[a:a + 4] = ob.enc_branch(SITE, CODE, True)
    return bytes(img)

if __name__ == '__main__':
    import verify_asm
    code = ob.fix_abs_branches(compiled.asm(ASM, CODE), CODE, ASM)
    print(len(code), 'bytes of code, branch errors:', verify_asm.check(ASM, CODE)[0])
