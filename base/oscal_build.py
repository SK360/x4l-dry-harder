# From Faux Pi, Copyright (c) 2026 OzarkVigilanceCommittee, MIT license (see LICENSE). Changed for X4L: Dry Harder.
"""On-screen multi-point calibration patch.

Applies on top of the 90 C base image (factory.py). Hooks:
  0x08000924  sensor conversion   vldr s0,=50.0   -> bl conv_hook
  0x08004608  main init           bl 0x08005fd0   -> bl cal_init
  0x08004752  100 ms UI tick      bl 0x08004ad4   -> bl ui_hook
  0x08002218  LCD frame send      b.w 0x08002f6e  -> b.w disp_hook
  0x08005504  drying-time adjust  push.w {r4-r12,lr} -> b.w ta_hook   (Always On timer)
Code at 0x08007000, constants at 0x08007800, saved points in flash page 0x0801F000,
working state in RAM 0x20001800 (above everything the firmware uses).
"""
import struct
import compiled

CODE   = 0x08007000
DATA   = 0x08007800
STRS   = DATA + 0x40
FONT   = 0x080069C4          # firmware's own 7-segment digit font
REC_FL = 0x0801F000          # flash page holding the saved calibration record
CS     = 0x20001800          # RAM state
REC    = CS + 0x40           # RAM copy of the record (140 bytes)
MAXPTS = 12
STRIDE = MAXPTS * 8          # bytes of points per chamber
REC_LEN = 8 + 2 * STRIDE + 4  # magic, n0, n1, ver, pad | points | crc32
REC_MAGIC = 0x31434644       # 'DFC1'
CS_MAGIC  = 0xCA1B0001

# Always On drying timer (dev). The factory keeps each chamber's time as seconds in a counter
# (0x20000540 left, 0x20000544 right; 48 h = 0x2A300 is the factory maximum, steps of 30 min) and
# the setting record at 0x20000748 (stride 5: +3 temperature C, +5 time in half-hours).
# Ring: 0, 0.5 ... 48 h, ON, 0 ... (ON only when the chamber's setting is 90 C / 194 F or below).
# ON lives in RAM only (S_AO); while ON the counter is topped up every 100 ms so the run never ends,
# and the time digits show --:On:-- blinking.
AO_MAX   = 0x2A300
AO_CNT   = 0x20000540
AO_SET   = 0x2000074B      # + 5 * chamber
AO_TBYTE = 0x2000074D      # + 5 * chamber
AO_SEL   = 0x200004CC      # selected chamber (0 = left)
AO_SEGA  = 0x2000049E      # icon/colon half of the time area: frame byte 2+i = SEGA[i] | digits[i]
                           # (0x2000049F, used in V8.3, is one byte late and dropped the SET/UP icons)
AO_IDLE  = 0x20000010      # word the factory clears on each time-adjust key press
AO_CAP   = 90
AO_CAP_F = 194             # 90 C in F: in F mode the setting record holds Fahrenheit
AO_UNIT  = 0x20000748      # setting record byte 0: 0 = Celsius, else Fahrenheit
D_AOG    = 0x60            # DATA offset: 7 packed bytes for "--:On:--"
D_AOM    = 0x68            # DATA offset: 7 bytes, the digit bits of frame bytes 2..8 (cleared first)
AO_MASK  = bytes([0xE0, 0xEF, 0xEF, 0xEF, 0xEF, 0xEF, 0x0F])
S_AO     = 0x3C            # 2 bytes in CS (zeroed by cal_init)

# DATA layout (offsets)
D_BASE, D_ID, D_C50, D_2P20, D_DISP, D_RAD, D_DMIN, D_DMAX, D_KMIN, D_KMAX, D_BIG = \
    0x00, 0x10, 0x18, 0x1C, 0x20, 0x24, 0x28, 0x2C, 0x30, 0x34, 0x38
# The firmware treats (reading + 2 C) as the chamber temperature: it regulates the reading to
# (setting - 2) and its normal screen shows reading + 2. The calibration screen shows the same
# reading + 2 (rounded), so matching it to the probe makes the chamber air settle at the setting.
DISP_ADD = 2.0
LIMITS = dict(dmin=-8.0, dmax=15.0, kmin=-8.0, kmax=15.0, radius=2.5)

# CS layout
S_MAGIC, S_STATE, S_SETCNT, S_CH, S_DIRTY, S_TIMER, S_CLR, S_K, S_LOCK, S_MSG, S_TICK, S_KSET, S_SK, \
    S_SLAST, S_TNOK, S_FRAME = 0x00, 0x04, 0x05, 0x06, 0x07, 0x08, 0x0A, 0x0C, 0x10, 0x11, 0x12, 0x13, \
    0x14, 0x18, 0x20, 0x28
ST_IDLE, ST_ARMING, ST_ARMED, ST_CAL = 0, 1, 2, 3
ARM_TICKS, ARMED_TICKS, CLEAR_TICKS, IDLE_TICKS, MSG_TICKS = 15, 50, 30, 150, 20

HOOKS = {   # address: (original bytes, kind, target label)
    0x08000924: ('9fed5b0a', 'bl',  'conv_hook'),
    0x08004608: ('01f0e2fc', 'bl',  'cal_init'),
    0x08004752: ('00f0bff9', 'bl',  'ui_hook'),
    0x08002218: ('00f0a9be', 'b.w', 'disp_hook'),
    0x08005504: ('2de9f05f', 'b.w', 'ta_hook'),
}

def ao_glyph_bytes():
    """Frame bytes 2..8 digit half for --:On:-- (factory packing at 0x08003AC8), colons included."""
    g = [0x04, 0x04, 0xFA, 0x26, 0x04, 0x04]          # - - O n - -   (font: a80 b40 c20 d10 f08 g04 e02)
    out = [(g[0] << 4) & 0xFF] + [((g[i] >> 4) | (g[i + 1] << 4)) & 0xFF for i in range(5)] + [g[5] >> 4]
    out[2] |= 0x10; out[4] |= 0x10                    # the two colons (frame bytes 4 and 6)
    return bytes(out)

G = {'C': 0x9A, 'A': 0xEE, 'L': 0x1A, 'r': 0x06, 'E': 0x9E, ' ': 0x00, '-': 0x04}
def glyphs(s): return bytes(G[c] for c in s) + b'\x00\x00'
STRINGS = ['CAL  L', 'CAL  r', 'CLEAr ', 'CAL   ']          # 8-byte slots

def m32(r, v): return f"movw {r}, #{v & 0xffff}\n    movt {r}, #{v >> 16}\n"

ASM = f"""
conv_hook:
    push {{r0, r1, r2, r3, r4, r5, r6, r7, r12, lr}}
    vpush {{s4, s5}}
    vpush {{s1, s2}}
    vmul.f32 s0, s3, s2
    {m32('r1', 0x2000013C)}    ldr r1, [r1]
    movs r5, #0
    cmp r1, r4
    it ne
    movne r5, #1
    {m32('r6', CS)}    {m32('r7', DATA)}    vldr s1, [r7, #{D_C50}]
    vsub.f32 s4, s0, s1
    add r1, r6, #{S_SLAST}
    add r1, r1, r5, lsl #2
    vstr s4, [r1]
    add r1, r7, #{D_BASE}
    add r1, r1, r5, lsl #3
    vldr s1, [r1]
    vldr s2, [r1, #4]
    vmul.f32 s3, s0, s2
    vsub.f32 s3, s3, s1
    mov r0, r5
    vmov.f32 s0, s4
    bl interp
    vadd.f32 s3, s3, s0
    add r1, r6, #{S_TNOK}
    add r1, r1, r5, lsl #2
    vstr s3, [r1]
    ldrb r0, [r6, #{S_STATE}]
    cmp r0, #{ST_CAL}
    bne ch_nok
    ldrb r0, [r6, #{S_CH}]
    cmp r0, r5
    bne ch_nok
    vldr s0, [r6, #{S_K}]
    vadd.f32 s3, s3, s0
ch_nok:
    vldr s0, [r7, #{D_2P20}]
    vmul.f32 s3, s3, s0
    vsub.f32 s0, s0, s0
    vpop {{s1, s2}}
    vpop {{s4, s5}}
    pop {{r0, r1, r2, r3, r4, r5, r6, r7, r12, lr}}
    mov r0, lr
    mvn lr, #0x7f
    bx r0

interp:
    {m32('r1', REC)}    add r2, r1, #4
    ldrb r2, [r2, r0]
    add r3, r1, #8
    cmp r0, #0
    it ne
    addne r3, r3, #{STRIDE}
    cmp r2, #0
    beq i_zero
    vldr s1, [r3]
    vcmpe.f32 s0, s1
    vmrs APSR_nzcv, fpscr
    bls i_end
i_loop:
    subs r2, r2, #1
    beq i_end
    vldr s2, [r3, #8]
    vcmpe.f32 s0, s2
    vmrs APSR_nzcv, fpscr
    blt i_mid
    adds r3, r3, #8
    vmov.f32 s1, s2
    b i_loop
i_mid:
    vldr s4, [r3, #4]
    vldr s5, [r3, #12]
    vsub.f32 s0, s0, s1
    vsub.f32 s5, s5, s4
    vsub.f32 s2, s2, s1
    vmul.f32 s0, s0, s5
    vdiv.f32 s0, s0, s2
    vadd.f32 s0, s0, s4
    bx lr
i_end:
    vldr s0, [r3, #4]
    bx lr
i_zero:
    movs r0, #0
    vmov s0, r0
    bx lr

add_point:
    push {{r4, r5, r6, r7, lr}}
    {m32('r4', REC)}    add r5, r4, #4
    add r5, r5, r0
    add r6, r4, #8
    cmp r0, #0
    it ne
    addne r6, r6, #{STRIDE}
    ldrb r7, [r5]
    {m32('r1', DATA)}    vldr s2, [r1, #{D_DMIN}]
    vcmpe.f32 s1, s2
    vmrs APSR_nzcv, fpscr
    bge ap_lo_ok
    vmov.f32 s1, s2
ap_lo_ok:
    vldr s2, [r1, #{D_DMAX}]
    vcmpe.f32 s1, s2
    vmrs APSR_nzcv, fpscr
    ble ap_hi_ok
    vmov.f32 s1, s2
ap_hi_ok:
    vldr s3, [r1, #{D_RAD}]
    movs r2, #0
    movs r3, #0
ap_c:
    cmp r2, r7
    bge ap_c_end
    add r12, r6, r2, lsl #3
    vldr s2, [r12]
    vsub.f32 s2, s2, s0
    vabs.f32 s2, s2
    vcmpe.f32 s2, s3
    vmrs APSR_nzcv, fpscr
    blt ap_skip
    ldrd r0, r1, [r12]
    add r12, r6, r3, lsl #3
    strd r0, r1, [r12]
    adds r3, r3, #1
ap_skip:
    adds r2, r2, #1
    b ap_c
ap_c_end:
    mov r7, r3
    cmp r7, #{MAXPTS}
    blt ap_ins
    {m32('r1', DATA)}    vldr s3, [r1, #{D_BIG}]
    movs r2, #0
    movs r3, #0
ap_n:
    add r12, r6, r2, lsl #3
    vldr s2, [r12]
    vsub.f32 s2, s2, s0
    vabs.f32 s2, s2
    vcmpe.f32 s2, s3
    vmrs APSR_nzcv, fpscr
    bge ap_n_next
    vmov.f32 s3, s2
    mov r3, r2
ap_n_next:
    adds r2, r2, #1
    cmp r2, #{MAXPTS}
    blt ap_n
ap_r:
    cmp r3, #{MAXPTS - 1}
    bge ap_r_end
    add r12, r6, r3, lsl #3
    ldrd r0, r1, [r12, #8]
    strd r0, r1, [r12]
    adds r3, r3, #1
    b ap_r
ap_r_end:
    movs r7, #{MAXPTS - 1}
ap_ins:
    mov r2, r7
ap_i_loop:
    cmp r2, #0
    beq ap_put
    add r12, r6, r2, lsl #3
    sub r12, r12, #8
    vldr s2, [r12]
    vcmpe.f32 s2, s0
    vmrs APSR_nzcv, fpscr
    ble ap_put
    ldrd r0, r1, [r12]
    strd r0, r1, [r12, #8]
    subs r2, r2, #1
    b ap_i_loop
ap_put:
    add r12, r6, r2, lsl #3
    vstr s0, [r12]
    vstr s1, [r12, #4]
    adds r7, r7, #1
    strb r7, [r5]
    pop {{r4, r5, r6, r7, pc}}

save_flash:
    push {{r4, r5, r6, lr}}
    {m32('r4', REC)}    {m32('r0', REC_MAGIC)}    str r0, [r4]
    movs r0, #1
    strb r0, [r4, #6]
    movs r0, #0
    strb r0, [r4, #7]
    mov r0, r4
    movs r1, #{REC_LEN - 4}
    bl #0x080039A4
    str r0, [r4, #{REC_LEN - 4}]
    cpsid i
    bl #0x08003E6C
    movw r0, #0x1307
    bl #0x08003D90
    {m32('r0', REC_FL)}    bl #0x08003DD4
    cmp r0, #0
    bne sf_done
    movs r5, #0
sf_loop:
    {m32('r0', REC_FL)}    add r0, r0, r5, lsl #2
    ldr r1, [r4, r5, lsl #2]
    bl #0x08003EA8
    cmp r0, #0
    bne sf_done
    adds r5, r5, #1
    cmp r5, #{REC_LEN // 4}
    blt sf_loop
sf_done:
    mov r6, r0
    bl #0x08003DAC
    cpsie i
    mov r0, r6
    pop {{r4, r5, r6, pc}}

cal_init:
    push {{r4, r5, r6, lr}}
    bl #0x08005FD0
    {m32('r4', CS)}    movs r0, #0
    movs r1, #0
ci_z:
    str r0, [r4, r1]
    adds r1, r1, #4
    cmp r1, #{0x40 + REC_LEN}
    blt ci_z
    {m32('r5', REC_FL)}    ldr r0, [r5]
    {m32('r1', REC_MAGIC)}    cmp r0, r1
    bne ci_done
    ldrb r0, [r5, #4]
    cmp r0, #{MAXPTS}
    bhi ci_done
    ldrb r0, [r5, #5]
    cmp r0, #{MAXPTS}
    bhi ci_done
    mov r0, r5
    movs r1, #{REC_LEN - 4}
    bl #0x080039A4
    ldr r1, [r5, #{REC_LEN - 4}]
    cmp r0, r1
    bne ci_done
    add r6, r4, #{REC - CS}
    movs r1, #0
ci_c:
    ldr r0, [r5, r1]
    str r0, [r6, r1]
    adds r1, r1, #4
    cmp r1, #{REC_LEN}
    blt ci_c
ci_done:
    {m32('r0', CS_MAGIC)}    str r0, [r4, #{S_MAGIC}]
    pop {{r4, r5, r6, pc}}

ui_hook:
    push {{r4, r5, r6, r7, lr}}
    bl #0x08005B94
    {m32('r4', CS)}    ldrb r0, [r4, #{S_TICK}]
    adds r0, r0, #1
    strb r0, [r4, #{S_TICK}]
    movs r1, #0
ao_u:
    add r2, r4, #{S_AO}
    ldrb r0, [r2, r1]
    cmp r0, #0
    beq ao_un
    {m32('r3', AO_SET)}    add r3, r3, r1
    add r3, r3, r1, lsl #2
    ldrb r3, [r3]
    {m32('r0', AO_UNIT)}    ldrb r0, [r0]
    cmp r0, #0
    ite eq
    moveq r0, #{AO_CAP}
    movne r0, #{AO_CAP_F}
    cmp r3, r0
    bls ao_keep
    movs r0, #0
    strb r0, [r2, r1]
    b ao_un
ao_keep:
    {m32('r3', AO_CNT)}    {m32('r0', AO_MAX)}    str r0, [r3, r1, lsl #2]
ao_un:
    adds r1, r1, #1
    cmp r1, #2
    blt ao_u
    ldrb r0, [r4, #{S_MSG}]
    cmp r0, #0
    beq u_nomsg
    subs r0, r0, #1
    strb r0, [r4, #{S_MSG}]
u_nomsg:
    {m32('r5', 0x20000553)}    ldrb r6, [r5]
    ldrb r0, [r5, #2]
    ldrb r1, [r5, #3]
    movs r7, #0
    cmp r0, #0
    beq u_both
    cmp r1, #0
    beq u_both
    movs r7, #1
u_both:
    ldrb r2, [r4, #{S_STATE}]
    cmp r2, #{ST_ARMING}
    beq st_arming
    cmp r2, #{ST_ARMED}
    beq st_armed
    cmp r2, #{ST_CAL}
    beq st_cal
    cmp r7, #0
    beq ui_orig
    {m32('r0', 0x20000534)}    ldrb r0, [r0]
    cmp r0, #6
    bne ui_orig
    movs r0, #{ST_ARMING}
    strb r0, [r4, #{S_STATE}]
    movs r0, #0
    strh r0, [r4, #{S_TIMER}]
    b ui_swallow
ui_orig:
    pop {{r4, r5, r6, r7, lr}}
    b.w #0x08004AD4
st_arming:
    cmp r7, #0
    beq ui_reset
    ldrh r0, [r4, #{S_TIMER}]
    adds r0, r0, #1
    strh r0, [r4, #{S_TIMER}]
    cmp r0, #{ARM_TICKS}
    blt ui_swallow
    movs r0, #{ST_ARMED}
    strb r0, [r4, #{S_STATE}]
    movs r0, #0
    strh r0, [r4, #{S_TIMER}]
    strb r0, [r4, #{S_SETCNT}]
    b ui_swallow
st_armed:
    tst r6, #1
    bne ui_reset
    tst r6, #8
    beq sa_wait
    ldrb r0, [r4, #{S_SETCNT}]
    adds r0, r0, #1
    strb r0, [r4, #{S_SETCNT}]
    cmp r0, #2
    bge cal_enter
sa_wait:
    ldrh r0, [r4, #{S_TIMER}]
    adds r0, r0, #1
    strh r0, [r4, #{S_TIMER}]
    cmp r0, #{ARMED_TICKS}
    bge ui_reset
    b ui_swallow
cal_enter:
    movs r0, #{ST_CAL}
    strb r0, [r4, #{S_STATE}]
    {m32('r0', 0x200004CC)}    ldrb r0, [r0]
    cmp r0, #0
    it ne
    movne r0, #1
    strb r0, [r4, #{S_CH}]
    movs r0, #0
    strh r0, [r4, #{S_TIMER}]
    strh r0, [r4, #{S_CLR}]
    str r0, [r4, #{S_K}]
    strb r0, [r4, #{S_DIRTY}]
    strb r0, [r4, #{S_KSET}]
    strb r0, [r4, #{S_MSG}]
    movs r0, #1
    strb r0, [r4, #{S_LOCK}]
    b ui_swallow
st_cal:
    ldrb r0, [r4, #{S_LOCK}]
    cmp r0, #0
    beq sc_chord
    ldrb r0, [r5, #2]
    ldrb r1, [r5, #3]
    orrs r0, r1
    bne sc_locked
    strb r0, [r4, #{S_LOCK}]
sc_locked:
    bic r6, r6, #6
    movs r7, #0
sc_chord:
    cmp r7, #0
    beq sc_nochord
    bic r6, r6, #6
    ldrh r0, [r4, #{S_CLR}]
    adds r0, r0, #1
    strh r0, [r4, #{S_CLR}]
    cmp r0, #{CLEAR_TICKS}
    blt sc_keys
    {m32('r1', REC)}    ldrb r0, [r4, #{S_CH}]
    add r1, r1, r0
    movs r0, #0
    strb r0, [r1, #4]
    str r0, [r4, #{S_K}]
    strb r0, [r4, #{S_KSET}]
    strh r0, [r4, #{S_CLR}]
    movs r0, #1
    strb r0, [r4, #{S_DIRTY}]
    strb r0, [r4, #{S_LOCK}]
    movs r0, #{MSG_TICKS}
    strb r0, [r4, #{S_MSG}]
    b sc_keys
sc_nochord:
    movs r0, #0
    strh r0, [r4, #{S_CLR}]
sc_keys:
    {m32('r1', DATA)}    tst r6, #2
    beq sc_noup
    vldr s0, [r4, #{S_K}]
    vmov.f32 s1, #1.0
    vadd.f32 s0, s0, s1
    vldr s1, [r1, #{D_KMAX}]
    vcmpe.f32 s0, s1
    vmrs APSR_nzcv, fpscr
    ble sc_up_ok
    vmov.f32 s0, s1
sc_up_ok:
    vstr s0, [r4, #{S_K}]
    bl note_k
sc_noup:
    {m32('r1', DATA)}    tst r6, #4
    beq sc_nodn
    vldr s0, [r4, #{S_K}]
    vmov.f32 s1, #1.0
    vsub.f32 s0, s0, s1
    vldr s1, [r1, #{D_KMIN}]
    vcmpe.f32 s0, s1
    vmrs APSR_nzcv, fpscr
    bge sc_dn_ok
    vmov.f32 s0, s1
sc_dn_ok:
    vstr s0, [r4, #{S_K}]
    bl note_k
sc_nodn:
    ldrb r0, [r5, #1]
    ldrb r1, [r5, #2]
    orrs r0, r1
    ldrb r1, [r5, #3]
    orrs r0, r1
    ldrb r1, [r5, #4]
    orrs r0, r1
    orrs r0, r6
    beq sc_idle
    movs r0, #0
    strh r0, [r4, #{S_TIMER}]
    b sc_set
sc_idle:
    ldrh r0, [r4, #{S_TIMER}]
    adds r0, r0, #1
    strh r0, [r4, #{S_TIMER}]
    cmp r0, #{IDLE_TICKS}
    bge cal_exit
sc_set:
    tst r6, #8
    bne cal_exit
    b ui_swallow
cal_exit:
    bl cal_commit
ui_reset:
    movs r0, #{ST_IDLE}
    strb r0, [r4, #{S_STATE}]
    movs r0, #0
    strh r0, [r4, #{S_TIMER}]
ui_swallow:
    movs r0, #0
    strb r0, [r5]
    pop {{r4, r5, r6, r7, pc}}

note_k:
    ldrb r0, [r4, #{S_CH}]
    add r1, r4, #{S_SLAST}
    add r1, r1, r0, lsl #2
    ldr r0, [r1]
    str r0, [r4, #{S_SK}]
    movs r0, #1
    strb r0, [r4, #{S_KSET}]
    bx lr

cal_commit:
    push {{r4, lr}}
    {m32('r4', CS)}    ldrb r0, [r4, #{S_KSET}]
    cmp r0, #0
    beq cc_save
    vldr s0, [r4, #{S_K}]
    vcmpe.f32 s0, #0
    vmrs APSR_nzcv, fpscr
    beq cc_save
    ldrb r0, [r4, #{S_CH}]
    vldr s0, [r4, #{S_SK}]
    bl interp
    vldr s1, [r4, #{S_K}]
    vadd.f32 s1, s0, s1
    vldr s0, [r4, #{S_SK}]
    ldrb r0, [r4, #{S_CH}]
    bl add_point
    movs r0, #1
    strb r0, [r4, #{S_DIRTY}]
cc_save:
    movs r0, #0
    str r0, [r4, #{S_K}]
    strb r0, [r4, #{S_KSET}]
    ldrb r0, [r4, #{S_DIRTY}]
    cmp r0, #0
    beq cc_done
    bl save_flash
    movs r0, #0
    strb r0, [r4, #{S_DIRTY}]
cc_done:
    pop {{r4, pc}}

disp_hook:
    {m32('r12', CS)}    {m32('r1', AO_SEL)}    ldrb r1, [r1]
    cmp r1, #0
    it ne
    movne r1, #1
    add r2, r12, #{S_AO}
    ldrb r2, [r2, r1]
    cmp r2, #0
    beq dh_main
    push {{r4, r5, r6}}
    {m32('r3', AO_SEGA)}    {m32('r5', DATA + D_AOG)}    ldrb r6, [r12, #{S_TICK}]
    and r6, r6, #8
    movs r1, #0
ao_dl:
    ldrb r2, [r3, r1]
    add r4, r5, #{D_AOM - D_AOG}
    ldrb r4, [r4, r1]
    bic r2, r2, r4
    cmp r1, #2
    it eq
    biceq r2, r2, #0x10
    cmp r1, #4
    it eq
    biceq r2, r2, #0x10
    cmp r6, #0
    bne ao_ds
    ldrb r4, [r5, r1]
    orrs r2, r4
ao_ds:
    add r4, r1, #2
    strb r2, [r0, r4]
    adds r1, r1, #1
    cmp r1, #7
    blt ao_dl
    pop {{r4, r5, r6}}
dh_main:
    ldrb r1, [r12, #{S_STATE}]
    cmp r1, #{ST_ARMED}
    blo dh_go
    push {{r4, r5, r6, r7}}
    add r2, r12, #{S_FRAME}
    movs r3, #0
dh_cp:
    ldrb r4, [r0, r3]
    strb r4, [r2, r3]
    adds r3, r3, #1
    cmp r3, #20
    blt dh_cp
    mov r7, r2
    {m32('r5', STRS)}    cmp r1, #{ST_ARMED}
    bne dh_cal
    ldrb r3, [r12, #{S_TICK}]
    tst r3, #4
    beq dh_done
    adds r5, r5, #24
    b dh_name
dh_cal:
    ldrb r3, [r12, #{S_MSG}]
    cmp r3, #0
    beq dh_c2
    adds r5, r5, #16
    b dh_temp
dh_c2:
    ldrb r3, [r12, #{S_CH}]
    add r5, r5, r3, lsl #3
dh_temp:
    ldrb r3, [r12, #{S_CH}]
    add r2, r12, #{S_TNOK}
    add r2, r2, r3, lsl #2
    vldr s0, [r2]
    vldr s1, [r12, #{S_K}]
    vadd.f32 s0, s0, s1
    {m32('r2', DATA)}    vldr s1, [r2, #{D_DISP}]
    vadd.f32 s0, s0, s1
    vcvt.s32.f32 s0, s0
    vmov r2, s0
    cmp r2, #0
    it lt
    movlt r2, #0
    cmp r2, #99
    it gt
    movgt r2, #99
    movs r3, #205
    mul r4, r2, r3
    lsrs r4, r4, #11
    movs r3, #10
    mls r6, r4, r3, r2
    {m32('r3', FONT)}    ldrb r4, [r3, r4]
    ldrb r6, [r3, r6]
    ldrb r3, [r7, #11]
    and r3, r3, #1
    bic r4, r4, #1
    orrs r4, r3
    strb r4, [r7, #11]
    ldrb r3, [r7, #12]
    and r3, r3, #1
    bic r6, r6, #1
    orrs r6, r3
    strb r6, [r7, #12]
dh_name:
    movs r3, #0
dh_nl:
    ldrb r4, [r5, r3]
    add r6, r3, #14
    ldrb r2, [r7, r6]
    and r2, r2, #1
    bic r4, r4, #1
    orrs r4, r2
    strb r4, [r7, r6]
    adds r3, r3, #1
    cmp r3, #6
    blt dh_nl
dh_done:
    mov r0, r7
    pop {{r4, r5, r6, r7}}
dh_go:
    b.w #0x08002F6E

ta_hook:
    push {{r4, r5, r6, r7, lr}}
    bl #0x08005B94
    mov r5, r0
    {m32('r4', CS)}    {m32('r0', AO_SEL)}    ldrb r6, [r0]
    cmp r6, #0
    it ne
    movne r6, #1
    add r7, r4, #{S_AO}
    ldrb r1, [r7, r6]
    {m32('r2', AO_CNT)}    add r2, r2, r6, lsl #2
    {m32('r3', AO_SET)}    add r3, r3, r6
    add r3, r3, r6, lsl #2
    ldrb r3, [r3]
    {m32('r0', AO_UNIT)}    ldrb r0, [r0]
    cmp r0, #0
    ite eq
    moveq r0, #{AO_CAP}
    movne r0, #{AO_CAP_F}
    cmp r3, r0
    ite hi
    movhi r3, #1
    movls r3, #0
    cmp r5, #2
    beq ta_up
    cmp r5, #4
    beq ta_dn
    b ta_orig
ta_up:
    cmp r1, #0
    beq ta_up2
    movs r0, #0
    strb r0, [r7, r6]
    {m32('r0', AO_MAX)}    str r0, [r2]
    b ta_orig
ta_up2:
    ldr r0, [r2]
    {m32('r1', AO_MAX)}    cmp r0, r1
    blo ta_orig
    cmp r3, #0
    bne ta_orig
    movs r0, #1
    strb r0, [r7, r6]
    b ta_done
ta_dn:
    cmp r1, #0
    beq ta_dn2
    movs r0, #0
    strb r0, [r7, r6]
    {m32('r0', AO_MAX)}    str r0, [r2]
    b ta_done
ta_dn2:
    ldr r0, [r2]
    cmp r0, #0
    bne ta_orig
    cmp r3, #0
    bne ta_orig
    movs r0, #1
    strb r0, [r7, r6]
    {m32('r0', AO_MAX)}    str r0, [r2]
    {m32('r0', AO_TBYTE)}    add r0, r0, r6
    add r0, r0, r6, lsl #2
    movs r1, #96
    strb r1, [r0]
ta_done:
    {m32('r0', 0x20000536)}    movs r1, #1
    strb r1, [r0]
    {m32('r0', AO_IDLE)}    movs r1, #0
    str r1, [r0]
    pop {{r4, r5, r6, r7, pc}}
ta_orig:
    pop {{r4, r5, r6, r7, lr}}
    push.w {{r4, r5, r6, r7, r8, r9, r10, r11, r12, lr}}
    b.w #0x08005508
"""

def enc_branch(pc, target, link):
    """Thumb-2 BL / B.W (T4) encoding."""
    imm = target - (pc + 4)
    assert -(1 << 24) <= imm < (1 << 24) and imm % 2 == 0
    S = (imm >> 24) & 1; I1 = (imm >> 23) & 1; I2 = (imm >> 22) & 1
    J1 = (~(I1 ^ S)) & 1; J2 = (~(I2 ^ S)) & 1
    hw1 = 0xF000 | (S << 10) | ((imm >> 12) & 0x3FF)
    hw2 = (0xD000 if link else 0x9000) | (J1 << 13) | (J2 << 11) | ((imm >> 1) & 0x7FF)
    return struct.pack('<HH', hw1, hw2)

def fix_abs_branches(code, base, asm):
    """Re-encode every absolute 'bl #addr' / 'b.w #addr' ourselves (keystone mis-encodes some)."""
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB, CS_MODE_MCLASS
    code = bytearray(code)
    insns = [l.strip() for l in asm.split('\n') if l.strip() and not l.strip().endswith(':')]
    dis = list(Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS).disasm(bytes(code), base))
    assert len(dis) == len(insns)
    for src, i in zip(insns, dis):
        parts = src.split()
        if parts[0] in ('bl', 'b.w') and parts[1].startswith('#'):
            assert i.size == 4
            o = i.address - base
            code[o:o + 4] = enc_branch(i.address, int(parts[1][1:], 16), parts[0] == 'bl')
    return bytes(code)

def assemble():
    names = ('conv_hook', 'cal_init', 'ui_hook', 'disp_hook', 'interp', 'add_point', 'save_flash', 'cal_commit',
             'st_cal', 'cal_exit', 'ta_hook')
    tail = "\n.align 2\nlabel_table:\n" + "".join(f".word {n}\n" for n in names)
    enc = compiled.asm(ASM + tail, CODE)
    full = bytes(enc)
    tab = struct.unpack(f'<{len(names)}I', full[-4 * len(names):])
    labels = {n: (v & ~1) for n, v in zip(names, tab)}
    enc = compiled.asm(ASM, CODE)
    code = bytes(enc)
    assert len(full) >= len(code)
    code = fix_abs_branches(code, CODE, ASM)
    return code, labels

def data_block(base_vals):
    """base_vals = (C1_L, k_L, C1_R, k_R): base linear calibration real = k*X - C1, X = S + 50."""
    b = bytearray(0x80)
    b[D_BASE:D_BASE + 16] = struct.pack('<4f', *base_vals)
    b[D_ID:D_ID + 8] = b'DFOC' + struct.pack('<I', 1)
    for off, v in ((D_C50, 50.0), (D_2P20, float(1 << 20)), (D_DISP, DISP_ADD + 0.5), (D_RAD, LIMITS['radius']),
                   (D_DMIN, LIMITS['dmin']), (D_DMAX, LIMITS['dmax']), (D_KMIN, LIMITS['kmin']),
                   (D_KMAX, LIMITS['kmax']), (D_BIG, 1e9)):
        b[off:off + 4] = struct.pack('<f', v)
    for i, s in enumerate(STRINGS):
        b[0x40 + 8 * i:0x40 + 8 * i + 8] = glyphs(s)
    b[D_AOG:D_AOG + 7] = ao_glyph_bytes()
    b[D_AOM:D_AOM + 7] = AO_MASK
    return bytes(b)

IDENTITY = (50.0, 1.0, 50.0, 1.0)

def build(image, base_vals=IDENTITY):
    img = bytearray(image)
    code, labels = assemble()
    assert len(code) <= DATA - CODE, len(code)
    o = CODE - 0x08000000
    assert all(x == 0xFF for x in img[o:o + 0x880]), "cave not blank"
    assert all(x == 0xFF for x in img[REC_FL - 0x08000000:REC_FL - 0x08000000 + 0x800]), "record page not blank"
    img[o:o + len(code)] = code
    d = DATA - 0x08000000
    img[d:d + 0x80] = data_block(base_vals)
    for addr, (orig, kind, lab) in HOOKS.items():
        a = addr - 0x08000000
        assert img[a:a + 4].hex() == orig, (hex(addr), img[a:a + 4].hex())
        img[a:a + 4] = enc_branch(addr, labels[lab], kind == 'bl')
    return bytes(img), labels, len(code)

if __name__ == '__main__':
    code, labels = assemble()
    print(len(code), {k: hex(v) for k, v in labels.items()})
