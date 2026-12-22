# X4L: Dry Harder - status output on USART0
"""Print each chamber's heating status on the board's TX/RX/GND header (USART0, 115200 8N1).

Output only: nothing here reads keys, changes a setting or touches the heaters. Every 2 s:

  FP L run=1 pwm=100 t=874 rh=12 set=100 htr=1286 rem=171234 ao=0
  FP R run=0 pwm=0 t=231 rh=41 set=60 htr=240 rem=14400 ao=0

  run  1 while the chamber is drying (the factory's per-chamber run flag)
  pwm  heater power now, 0-100 % (TIMER0 CH1CV / CH2CV, period 800; value / 8)
  t    chamber temperature in 0.1 C, as the dryer shows it (sensor reading + 2 C, see
       ON-SCREEN CALIBRATION.txt), so it includes your calibration
  rh   chamber humidity in %
  set  temperature setting in C (also in Fahrenheit mode)
  htr  heater thermistor in 0.1 C (the value E1 checks against 140.0 C)
  rem  drying time left in seconds (172800 = 48 h; Always On keeps it there)
  ao   1 while Always On is selected for that chamber

Each line starts and ends with CR LF, so the firmware's own debug messages (which have no
line ends) never run into it.

Hook (factory bytes -> patched):
  0x08004726  bl 0x08004050  (the main loop's 1 s tick)  -> bl st_tick
st_tick calls the original routine first, then prints every second time.
Code and strings at 0x08007C00 (free flash after the on-screen calibration data), one
counter byte at 0x20001A10. Needs the on-screen calibration build (the default since V8.7);
the Always On flag lives in its RAM state.
"""
import os, struct, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build  # noqa: E402,F401  (finds the kit and our other folders)
from keystone import Ks, KS_ARCH_ARM, KS_MODE_THUMB
import oscal_build as ob

CODE   = 0x08007C00
STRS   = 0x08007D00
COUNT  = 0x20001A10
PERIOD = 2                       # seconds between status lines

HOOK      = 0x08004726
TICK_ORIG = 0x08004050           # factory routine called once a second (watchdog feed)
PRINTF    = 0x08000284           # factory printf to USART0
SENS_PTR  = 0x2000013C           # -> per-chamber sensor block: +0x2C temperature, +0x30 humidity (floats)
RUN_PTR   = 0x200001BC           # -> heater state: +0x5C + ch = run flag
SET_C     = 0x2000055E           # 2 bytes per chamber; byte 0 = setting in C
HEAT_T    = 0x200001CE           # int16 x2, 0.1 C
TIME_S    = 0x20000540           # uint32 x2, seconds left
TIMER_CV  = 0x40012C38           # CH1CV left, CH2CV right
AO_FLAG   = ob.CS + ob.S_AO      # on-screen build: Always On per chamber
OSCAL_UI  = 0x08004752           # oscal hook site, to check the base image

FMT = "\r\nFP {} run=%d pwm=%d t=%d rh=%d set=%d htr=%d rem=%d ao=%d\r\n"

def m32(r, v): return ob.m32(r, v)

ASM = f"""
st_tick:
    push {{r4, r5, r6, lr}}
    bl #0x{TICK_ORIG:08x}
    {m32('r4', COUNT)}    ldrb r0, [r4]
    adds r0, #1
    cmp r0, #{PERIOD}
    bhs st_print
    strb r0, [r4]
    pop {{r4, r5, r6, pc}}
st_print:
    movs r0, #0
    strb r0, [r4]
    movs r5, #0
st_loop:
    bl st_line
    adds r5, #1
    cmp r5, #2
    blo st_loop
    pop {{r4, r5, r6, pc}}
st_line:
    push {{r4, r6, r7, lr}}
    sub sp, #24
    {m32('r0', SENS_PTR)}    ldr.w r0, [r0, r5, lsl #2]
    vmov.f32 s1, #0.5
    vldr s0, [r0, #0x30]
    vadd.f32 s0, s0, s1
    vcvt.s32.f32 s0, s0
    vstr s0, [sp]
    vldr s0, [r0, #0x2c]
    vmov.f32 s2, #2.0
    vadd.f32 s0, s0, s2
    vmov.f32 s2, #10.0
    vmul.f32 s0, s0, s2
    vadd.f32 s0, s0, s1
    vcvt.s32.f32 s0, s0
    vmov r6, s0
    {m32('r0', SET_C)}    ldrb.w r0, [r0, r5, lsl #1]
    str r0, [sp, #4]
    {m32('r0', HEAT_T)}    ldrsh.w r0, [r0, r5, lsl #1]
    str r0, [sp, #8]
    {m32('r0', TIME_S)}    ldr.w r0, [r0, r5, lsl #2]
    str r0, [sp, #12]
    {m32('r0', AO_FLAG)}    ldrb r0, [r0, r5]
    str r0, [sp, #16]
    {m32('r0', TIMER_CV)}    ldr.w r7, [r0, r5, lsl #2]
    lsrs r7, r7, #3
    {m32('r0', RUN_PTR)}    ldr r0, [r0]
    add r0, r0, r5
    ldrb r1, [r0, #0x5c]
    mov r2, r7
    mov r3, r6
    {m32('r0', STRS)}    cmp r5, #0
    it ne
    addne r0, r0, #0x40
    bl #0x{PRINTF:08x}
    add sp, #24
    pop {{r4, r6, r7, pc}}
"""

LABELS = ('st_tick',)

def assemble():
    ks = Ks(KS_ARCH_ARM, KS_MODE_THUMB)
    tail = "\n.align 2\n" + "".join(f".word {n}\n" for n in LABELS)
    full = bytes(ks.asm(ASM + tail, CODE)[0])
    tab = struct.unpack(f'<{len(LABELS)}I', full[-4 * len(LABELS):])
    labels = {n: v & ~1 for n, v in zip(LABELS, tab)}
    code = ob.fix_abs_branches(bytes(ks.asm(ASM, CODE)[0]), CODE, ASM)
    return code, labels

def strings():
    out = bytearray()
    for side in 'LR':
        s = FMT.format(side).encode() + b'\0'
        assert len(s) <= 0x40
        out += s + b'\0' * (0x40 - len(s))
    return bytes(out)

def apply(img):
    """Add the status output to a kit on-screen calibration image (any heat level)."""
    img = bytearray(img)
    assert img[OSCAL_UI - 0x08000000:OSCAL_UI - 0x08000000 + 4].hex() != '00f0bff9', \
        "needs the on-screen calibration build"
    code, labels = assemble()
    assert len(code) <= STRS - CODE, len(code)
    o, s = CODE - 0x08000000, STRS - 0x08000000
    assert all(x == 0xFF for x in img[o:s + 0x80]), "cave at 0x08007C00 not blank"
    img[o:o + len(code)] = code
    img[s:s + 0x80] = strings()
    a = HOOK - 0x08000000
    assert bytes(img[a:a + 4]) == ob.enc_branch(HOOK, TICK_ORIG, True), img[a:a + 4].hex()
    img[a:a + 4] = ob.enc_branch(HOOK, labels['st_tick'], True)
    return bytes(img)

if __name__ == '__main__':
    import verify_asm
    code, labels = assemble()
    errs, _ = verify_asm.check(ASM, CODE)
    print(len(code), 'bytes of code,', {k: hex(v) for k, v in labels.items()}, 'branch errors:', errs)
