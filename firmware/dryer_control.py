# X4L: Dry Harder - serial commands and the heater limit
"""Let a controller on the TX/RX/GND header change a chamber's settings and start or stop it.

Builds on dryer_status.py (needs its status output already in the image). 115200 8N1.

COMMAND LINE (sent to the dryer)          !<side><cmd><number>*<checksum>\\n
  side      L or R
  cmd       T  temperature setting in C          (40 .. the image's heat level)
            H  drying time in half hours           (1 .. 96 = 0.5 .. 48 h)
            A  Always On                           (1 on, 0 off)
            M  material preset                     (1 .. 9: PLA ABS PETG PET PC ASA PA PA-CF TPU)
            S  drying                              (1 start, 0 stop)
  checksum  two UPPERCASE hex digits: XOR of every character between ! and *
  e.g.      !LT85*15      left chamber to 85 C
Anything else (wrong checksum, wrong shape, the ESP32's boot text) is ignored without a reply.

REPLY (from the dryer)                    FPR <side><cmd><number> <result> <value>
  result    OK, BUSY (someone is in a menu at the panel, or calibrating), RANGE (number outside
            the limits above), CAP (Always On needs 90 C / 194 F or below), LIMIT (the panel's own
            limit stopped short, value = where it stopped), FAIL, CMD (unknown command letter)
  value     the setting afterwards (T: C, H: half hours, A: 0/1, M: preset, S: 0/1)
Every 2 s also:                           FPX mat=<L>,<R> tset=<L>,<R> unit=<0 C / 1 F>
  (tset = the time setting in half hours, the value a start counts down from)

HEATER LIMIT (apply(img, hl=True) only; build tag "+hl32")
  C  heater limit in C   (0 = none, 95 .. 135)   e.g. !LC112*xx
  O  aim offset below the limit, 0.1 C   (0 .. 100, default 20)
  K  gain, % per C                       (0 .. 50,  default 2)
  I  integral time, s                    (0 .. 255, default 60; 0 = no integral)
  D  lead time, s                        (0 .. 30,  default 5)
  W  start power on entering the zone, % (0 .. 100, default 20)
  (defaults = the tuning that held a real X4 Lite flat to +-0.3 C on 2026-12-11)
  A ceiling on the chamber's heater thermistor, for heaters whose thermal cutoff opens below the
  firmware's own heater aim. C is per chamber; O K I D W are shared (send with either chamber
  letter). All are accepted even with a menu open (they change no setting) and kept in RAM only
  (0x20001B60, 64 bytes): after power-up the tuning is back at its defaults and each limit at
  the one the image was built with (apply(..., limits=(L, R)); (0, 0) = none, and the dryer then
  behaves exactly as without the feature until the controller sends one).
  FPX gains " hl=<L>,<R> ht=<O>,<K>,<I>,<D>,<W> hc=<L>,<R>" (hc = each chamber's ceiling, %).
  How: the two factory routines every heater output goes through (0x08000D88 left, 0x08000E1C
  right: store the output at heater state +0x50/+0x54, then write TIMER0 CH1CV/CH2CV) are
  replaced by one that stores the firmware's value unchanged and writes the timer with
  min(firmware value, ceiling, backstop). (A first version stored the lowered value; in warm-up
  the firmware holds its output rather than adjusting it, so each cut stuck and power only
  ratcheted down.) While a limit is set the timer is recalculated about every 100 ms.
  Ceiling (once a second): the heater reading lags the element by about 10 s, so the controller
  predicts it D seconds ahead from the last 4 s (Sp = S + D * rate; the firmware's own reading
  changes every 2 s). Once Sp comes within 8 C of the aim (limit - O) the ceiling starts at W %
  and a PI loop (K, I) trims it toward the aim; the integral never winds upward while the
  firmware asks for less than the ceiling. Full power comes back only if Sp falls 30 C below the
  aim. Changing a limit keeps the controller's state (the ceiling carries on from where it
  was, so a change gives no kick); setting 0 releases the chamber and the next limit starts fresh.
  Backstop: whatever the PI says, power tapers to zero over the last 3.2 C below the limit,
  using the higher of S and Sp. When the backstop is what holds the output below the ceiling,
  the integral is pulled down to the backstop's value that second (v3.2: before, the ceiling
  stayed above what the backstop let through, and with the heater's ~13 s lag the backstop
  alone then cycled the heater +-2.5 C on a cold start, seen live 11 Dec 2026).
  The timer value is never above the firmware's own; setting a limit (or 0) applies it to that
  chamber at once. E1 (140 C), E2 and all other checks are unchanged.

HOW THE COMMANDS WORK
  T, H, A and M call the panel's own screen routines (temperature 0x08005300, time 0x08005504
  with the base's Always On wrapper, material 0x0800498C), feeding them UP/DOWN key events from
  here instead of the touch keys, with the chosen chamber selected only for that call. Every
  limit, rounding rule and Always On rule is the panel's. M also sets the preset's hours (preset_hours.py). The settings record is saved to flash
  once per command (the panel saves on every key press).
  S copies the panel's long-press start/stop (main loop, 0x080046A6 - 0x08004716) exactly.
  Without hl, nothing here reads or writes a heater output, a heater limit or a fault check.

RECEIVING
  DMA0 channel 4 copies every received byte into a 256-byte ring in RAM (the factory firmware
  enables USART0's receiver and its DMA request but sets up no channel). Checked every 100 ms,
  at most one command per check.

Hooks (factory/base bytes -> patched):
  0x08004752  bl 0x08007308 (base UI tick)   -> bl cmd_ui   (calls 0x08007308 first)
  0x08005B94  push.w {r4-r11, lr} (key scan) -> b.w ks_hook (returns the command's key event)
  0x08004DE4  cmp r0, #0; itt eq (save)      -> b.w sv_hook (holds saves until the command ends)
  hl only:
  0x08000D88  ldr r1, [pc, #12]; mov r2, r0  -> b.w hl_setL  (left heater output)
  0x08000E1C  ldr r1, [pc, #12]; mov r2, r0  -> b.w hl_setR  (right heater output)
Code at 0x08008000, strings at 0x08008800 (hl: 0x08009800), RAM 0x20001A20 - 0x20001B5F (hl: to 0x20001B9F).
Also replaces the boot line (factory "Software version: V0.1.2, Date:Nov 14 2025") with
  X4L Dry Harder 1.1
The ESP32 knows the dryer has started by the name at the front (updater_core.cpp and x4l-dryer.yaml).
What is in the build ("+stat+ctl+hl41") follows after the end of the text. It is never printed;
our tools look for "+hl4" there.
"""
import os, struct, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import build  # noqa: E402,F401  (finds our other folders)
import compiled
import oscal_build as ob
import dryer_status as us
import fan_fix
import preset_hours

CODE  = 0x08008000
STRS  = 0x08008800
ST    = 0x20001A20       # +0 magic, +4 rd, +5 len, +6 key event, +7 hold saves, +8 save held, +9 tick,
                         # +0xC save argument, +0x10 scratch
RXBUF = 0x20001A40
RXLEN = 256
LINE  = 0x20001B40
LINEMAX = 24
MAGIC = 0x4C544346
FPX_TICKS = 20           # 100 ms ticks between FPX lines

UI_HOOK  = 0x08004752; UI_ORIG = 0x08007308
KS_HOOK  = 0x08005B94; KS_BYTES = '2de9f04f'
SV_HOOK  = 0x08004DE4; SV_BYTES = '002804bf'

H_TEMP, H_TIME, H_MAT = 0x08005300, 0x08005504, 0x0800498C
PRINTF   = 0x08000284
NOTIFY   = 0x08001118     # factory: (0x81, 0x2000054C) after a run state change
DMA0     = 0x40020000     # channel 4: CTL +0x58, CNT +0x5C, PADDR +0x60, MADDR +0x64
RCU_AHB  = 0x40021014
USART0   = 0x40013800
MENU     = 0x20000534     # menu screen, 6 = none
SEL      = 0x200004CC     # selected chamber
PAIRC    = 0x2000055E     # 2 bytes per chamber: C, F
REC      = 0x20000748     # settings record: +0 unit, +3/+8 setting, +4/+9 material, +5/+10 time (half hours)
CNT      = 0x20000540     # uint32 x2, seconds left
RUN      = 0x20000550     # per chamber: active setpoint, 0 = not drying
RUNBLK   = 0x2000054C
FLAG_AE  = 0x200004AE     # per chamber: set by the panel's start/stop
TICK1S   = 0x20000010
AOF      = ob.CS + ob.S_AO
CALST    = ob.CS + ob.S_STATE

# Heater limit (hl=True builds only). Per-chamber ceiling on the heater thermistor, in whole C (0 = none),
# set with the C command and enforced where the firmware sets each heater's power.
HL       = 0x20001B60     # 64 bytes above the factory stack (SP 0x20000FB8):
#   +0 magic  +4 left limit (C)  +5 right limit (C)  tuning, shared: +6 aim offset (0.1 C)  +7 gain (%/C)
#   +8 integral time (s)  +9 lead time (s)  +10 start (%)  +11 100 ms tick count
#   +16 left / +40 right chamber state (24 bytes): +0..+7 heater readings 3,2,1,0 s ago (int16, 0.1 C)
#       +8 integral (int32, PWM counts x 64)  +12 ceiling (int16, PWM counts)  +14 predicted heater (int16)
#       +16 in the control zone  +17 primed (state valid)  +18 heater reading 4 s ago (int16)
#       +20 lowest backstop value that held the output below the ceiling this second (int16, PWM counts; 800 = none)
#   The firmware updates its heater reading every 2 s, so the rate is taken over 4 s (always 2 updates).
HL_MAGIC = 0x32334C48     # 'HL32': a different value from earlier builds, so their RAM is never taken as tuning
HL_MIN, HL_MAX = 95, 135
HL_BACK  = 32             # 0.1 C: hard backstop, power tapers to zero over the last 3.2 C (x25 = 800)
HL_DEF   = dict(off=20, kp=2, ti=60, lead=5, start=20)   # tuned live on a Space Pi X4 Lite, 2026-12-11
HL_LIMITS = (0, 0)       # power-up limits L, R in C (0 = none); apply(..., limits=) sets them per build
HL_ENTER = 80             # 0.1 C: the ceiling takes over once the predicted heater is within 8 C of the aim
HL_EXIT  = 300            #   and hands back full power only if it falls 30 C below it (hysteresis: the
                          #   prediction dips after every cut, and leaving the zone on a dip gave full power)
HL_TUNE  = (('O', 6, 100), ('K', 7, 50), ('I', 8, 255), ('D', 9, 30), ('W', 10, 100))   # letter, offset, max
PWM_TOP  = 800            # TIMER0 period; 50 * 16 = 800
HEAT_T   = us.HEAT_T      # int16 x2, heater thermistor in 0.1 C
HEATST   = us.RUN_PTR     # -> heater state: +0x50 left output, +0x54 right output (0..800)
TIMER0   = 0x40012C00     # CH1CV +0x38 left, CH2CV +0x3C right
SET_L, SET_R = 0x08000D88, 0x08000E1C       # factory: store output, then timer_channel_output_pulse_value_config
SET_BYTES = {SET_L: '03490246', SET_R: '03490246'}
SET_CV   = 0x0800596C

# Learned heater limit (apply(..., learn=True), build tag "+hl41"). Each heater's thermal cutoff opens
# hotter the warmer the chamber air is (on the test dryer's left heater, 32 trips: about 95.5 + 0.244 x air).
# The dryer starts with no learned limit. When a heater's cutoff opens while drying, it records the
# heater peak and the air at that moment, and keeps that heater's trip line as its value at 100 C air
# (L100), using a slope of 1/4, less a gap for trips in hot air (HL4_GAP). Each later trip lowers it. From then on the chamber's limit follows the air:
#   target = L100 - (100 C - air) / 4 - margin,  air held between 85 and 100 C,
#   margin = 2.0 C at 85 C air or below, shrinking to 0 at 100 C (the heater needs ~25 % there),
#   limit  = target + aim offset (the controller above aims at limit - offset, i.e. at the target).
# The C command's limit, when set, caps it. Learned lines and trip counts are saved in flash.
LEARN    = False
HL4      = 0x20001BA0     # 128 bytes after the HL block:
#   +0 magic  +4 save pending  +8 / +10 left / right recent highest air (int16, 0.1 C, falling HL4_ADECAY a second)
#   +12 / +13 left / right seconds since the request was last cut below half its recent highest (to 255)
#   +14 / +15 left / right request below half its recent highest now
#   +16 left / +64 right side (48 bytes):
#       +0 recent highest heater reading (int16, 0.1 C, falling HL4_HDECAY a second)  +2..+25 the air at the last 24
#       readings (low byte of 0.1 C; the rest comes from the air now, within 12.7 C)
#       (the readings are at HL5 +96 / +144)  +32 ring index  +33 seconds the
#       chamber has been drying with the heater output >= HL4_PMIN
#       (to 255)  +34 seconds since the last trip (uint16)  +36 limit in force (int16, 0.1 C, 0 = none)
#       +38 recent highest request (heater state +0x50, before the limit) / 8, falling 1 per second
#       (100 % -> 50 % in 50 s)  +39 readings in the ring (to 24)
#       +40 last trip: heater peak  +42 air (int16, 0.1 C)  +44 learned L100 (int16, 0.1 C, 0 = none)
#       +46 trips counted (uint16)
#   +112 flash record being written (16 bytes)
HL4_MAGIC = 0x30344C48    # 'HL40'
HL4_FL   = 0x0801E800     # flash page: +0 magic, +4/+6 L100 L/R, +8/+10 trips L/R, +12/+13 status L/R,
                          #   +14/+15 failed checks L/R, +16 CRC-32 of +0..+15
HL4_REC_MAGIC = 0x4C4C4835   # '5HLL'
HL4_PMIN = 120            # heater output (of 800) that counts as powered: 15 %
HL4_CUTWIN = 20           # ... and the dryer's own request (before the limit) not cut to under half its recent
                          #   highest in the 20 s before the heater's peak. The factory drops from 100 % to 25 %
                          #   when the air reaches 85 % of the target or an unlimited heater reaches target + 30 C,
                          #   and the heater then falls just as fast as after a trip, but ~10 s later (sensor lag).
                          #   A trip peaks first; a cut after the peak (the left's cold trips come at ~85 C air,
                          #   just as the factory cuts) doesn't hide it. The request, not the output, so the
                          #   limit's own cuts are never taken for the dryer's.
HL4_WIN  = 24             # s of readings kept. 16 was too short: the recorded trips take 15-20 s to fall 5 C
                          # from the peak, so the peak was always the oldest reading, which is not accepted
HL4_DROP = 50             # 0.1 C: a trip = the heater 5.0 C below its highest reading of the last 24 s, that
                          #   highest being a real peak (not the oldest reading: then the heater was already
                          #   falling 24 s ago; a trip is caught ~15-20 s after its peak)
                          #   (45 recorded trips fell 7.3-10.7 C in 16 s; held runs at most 2.8 C)
HL4_HDECAY = 1            # ... and that peak no lower than the recent highest, which falls 0.1 C a second: a
                          #   point part way down a longer fall (after the factory cuts its power) is not a peak
HL4_PEAK = 1000           # ... and that peak at 100.0 C or more
HL4_ADROP = 20            # ... and the air no more than 2.0 C under its recent highest: an open lid pulls the
HL4_ADECAY = 1            #   air down fast (and the heater with it); after a trip the air falls slowly.
                          #   The recent highest falls 0.1 C a second (6 C a minute) to follow normal changes.
HL4_GAP  = 20             # 0.1 C kept between a trip in hot air and the line taken from it: 0 at 85 C air or below,
                          #   2.0 C at 100 C or above (there the limit's own margin is 0, so without this the
                          #   limit lands on the trip and the heater trips again: 5 trips in 11 min, right
                          #   heater, 2026-12-21). A trip in cooler air is covered by the limit's margin.
HL4_STEP = 10             # 0.1 C: a repeat trip in a learning run, or a trip in a check, lowers the line at least this
HL4_FLOOR = 1100          # lowest L100 a trip can set, 110.0 C (a heater that trips lower still gets 104 C+)
AIR_L, AIR_R = 0x2000002C, 0x200000B4       # air sensor blocks: +0x2B fault, +0x60 air (int32, 0.1 C)
                          # The air used here is +0x60 + 2.0 C: what the dryer's screen, the FP t= field and
                          # Home Assistant show (the factory shows reading + 2), which the trip line was fitted to.
CRC32    = 0x080039A4     # factory: crc(ptr, len)
FL_UNLOCK, FL_CLEAR, FL_ERASE, FL_WRITE, FL_LOCK = 0x08003E6C, 0x08003D90, 0x08003DD4, 0x08003EA8, 0x08003DAC
FMT_T = "\r\nFPT %s trip=%d peak=%d air=%d line=%d was=%d mode=%d\r\n"
FMT_S = "\r\nFPT saved=%d line=%d,%d trips=%d,%d st=%d,%d\r\n"
FMT_L = "\r\nFPL lim=%d,%d line=%d,%d trips=%d,%d st=%d,%d res=%d,%d\r\n"

# Calibration (learn builds). A line is only learned or changed in a calibration run, which is chosen:
#   panel: hold UP+DOWN until CAL blinks, SET three times (twice is still air calibration): a choice
#          screen for the selected chamber, UP/DOWN between LEArn / CHEc / CLEAr, SET does it, the
#          chamber key or 10 s without a key leaves. Serial: Y1 learn, Y2 check, Y0 cancel, Z0 clear.
#   learning run  the chamber is set to 100 C and started; no limit (the C cap ignored) until the heater
#                 trips; the line is taken from that trip (replacing any old one, even a verified one)
#                 and the rest of the run uses it, a further trip in the run lowering it 1 C or more.  Endings: trip
#                 -> 'learned, not checked' (donE); no trip and the air held at 98 C or more for 10 min
#                 -> 'no limit needed', line cleared (nonE); 2 h with neither -> nothing changes (FAIL).
#   checking run  needs a line and the air under 40 C (else NOLINE / WARM, screen noLin / HOt); set to
#                 100 C and started with the line: air held 10 min with no trip -> 'verified' (PASS);
#                 a trip lowers the line by the formula and at least 1 C -> 'learned, not checked'
#                 (rEdo), or after 3 failed checks in a row 'failed' (FAIL), keeping the lowest line.
#                 2 h without holding: FAIL, nothing changes. Stopped early: nothing changes.
#   normal runs   use the line, never change it; trips are counted and reported (FPT mode=0). From the
#                 second trip in one normal run the limit is lowered for the rest of that run only
#                 (that trip's line - 1 C, each later trip lower still), so a cutoff that has weakened
#                 since it was checked doesn't cycle all run; nothing is saved.
# Stopping a calibration run before it ends, or Y0, cancels it and nothing changes.
HL5      = 0x20001C20     # 192 bytes: +0 left / +16 right (16 each):
#   +0 mode (0 normal, 1 learning, 2 checking)  +1 learning run has tripped  +2 last result (1 donE,
#   2 nonE, 3 FAIL (no result), 4 PASS, 5 rEdo, 6 FAIL after 3 checks)  +3 RUN last second
#   +4 seconds air >= 98 C (u16)  +6 seconds in this calibration run (u16)  +8 run requested (1 learn,
#   2 check)  +9 status (0 none, 2 learned not checked, 4 verified, 5 no limit, 6 failed; FPL st= also
#   gives 1 learning (until its trip), 3 checking)  +10 failed checks in a row  +11 trips in this
#   normal run  +12 this run's lowered line (int16, 0.1 C, 0 = none)
#   +32 queued step (1 T100, 2 S1, 3 check it started)  +33 its side  +34 message ticks left (u16,
#   0xFFFF = until a key)  +36 message (index into MSG_TEXT)  +37 its side  +38 ticks shown
#   +39 ticks since the menu entered air calibration  +41 choice screen (0 off, 1 left, 2 right)
#   +42 choice (0 learn, 1 check, 2 clear)  +43 ticks without a key there
#   +44 flash record being written (20 bytes)  +64 screen frame copy (20 bytes)
#   +96 / +144 left / right: the last 24 heater readings, one a second (int16)
HL5_COLD = 400            # 0.1 C: a checking run must start with the air under 40 C
HL5_HOLDAIR = 980         # 0.1 C: air that counts as reached (setting 100 C)
HL5_HOLD = 600            # seconds at HL5_HOLDAIR or above that end a learning / checking run
HL5_RUNMAX = 7200         # seconds: a calibration run that ends neither way gives up
HL5_WIN  = 15             # ticks (100 ms): a third SET this soon after the menu opened air calibration
HL5_IDLE = 100            # ticks: the choice screen closes after 10 s without a key
HL5_TMP  = 50             # ticks: start / refusal messages
KIT_CS   = 0x20001800     # base on-screen calibration state: +4 state (3 = calibrating) +6 chamber +0x12 tick
KIT_DH_GO = 0x080076D8    # base screen hook's last branch (b.w 0x08002F6E): learn builds overlay messages here
LCD_SEND = 0x08002F6E
KEY_EV   = 0x20000553     # key event latch (1 chamber, 2 up, 4 down, 8 set); the scan returns it to every
                          # caller until the 100 ms tick clears it, so a press used here is cleared at once
MSG_TEXT = ['LEArn', 'donE', 'nonE', 'FAIL', 'PASS', 'rEdo', 'FAIL', 'CHEc', 'CLEAr', 'noLin', 'HOt', 'bUSY']
M_LEARN, M_CHECK, M_CLEAR, M_NOLINE, M_WARM, M_BUSY = 0, 7, 8, 9, 10, 11     # 1-6 are the results
GLYPH = {'H': 0x6E, 'E': 0x9E, 'A': 0xEE, 't': 0x1E, 'd': 0x76, 'o': 0x36, 'n': 0x26, 'F': 0x8E,
         'I': 0x60, 'L': 0x1A, 'P': 0xCE, 'S': 0xBC, 'r': 0x06, ' ': 0x00, 'C': 0x9A, 'c': 0x16,
         'O': 0xFA, 'i': 0x20, 'b': 0x3E, 'U': 0x7A, 'Y': 0x7C}

RC = ['OK', 'BUSY', 'RANGE', 'CAP', 'FAIL', 'CMD', 'LIMIT', 'NOLINE', 'WARM']    # the last two: learn builds
RC_OK, RC_BUSY, RC_RANGE, RC_CAP, RC_FAIL, RC_CMD, RC_LIMIT, RC_NOLINE, RC_WARM = range(9)
FMT_R = "\r\nFPR %s %s %d\r\n"          # the factory printf has no %c
FMT_X = "\r\nFPX mat=%d,%d tset=%d,%d unit=%d\r\n"
FMT_XH = "\r\nFPX mat=%d,%d tset=%d,%d unit=%d hl=%d,%d ht=%d,%d,%d,%d,%d hc=%d,%d\r\n"
S_FMT_R, S_FMT_X, S_RES = STRS, STRS + 0x20, STRS + 0x60
STRS_HL = 0x08009800      # hl builds: strings moved up so the code can grow past 2 KB (flash is blank up to the
                          # calibration page at 0x0801F000); the build without hl keeps the layout above

def _layout(hl):
    """Point the string addresses at this build's layout (the asm text and strings() read these globals)."""
    global STRS, S_FMT_R, S_FMT_X, S_RES, S_FMT_T, S_FMT_S, S_FMT_L, S_SIDE, S_Q, S_MSG
    STRS = STRS_HL if hl else 0x08008800
    S_FMT_R, S_FMT_X, S_RES = STRS, STRS + 0x20, STRS + (0xA0 if hl else 0x60)
    S_FMT_T, S_FMT_S, S_FMT_L, S_SIDE = STRS + 0x100, STRS + 0x140, STRS + 0x180, STRS + 0x1C0
    S_Q, S_MSG = STRS + 0x1D0, STRS + 0x210      # queued command lines (4 x 16), message glyphs (12 x 8)

def m32(r, v): return ob.m32(r, v)

def hl_init_text():
    """Inside ctl_init: defaults unless the block already holds this build's magic."""
    return f"""{"    bl hl4_init" + chr(10) if LEARN else ""}    {m32('r0', HL)}    ldr r1, [r0]
    {m32('r2', HL_MAGIC)}    cmp r1, r2
    beq hi_done
    bl hl_defaults
hi_done:
"""

def fpx_hl_text():
    """FPX extra fields: hl=L,R ht=offset,gain,integral,lead,start hc=ceiling% L,R (100 when not limiting)."""
    t = f"""    {m32('r0', HL + 4)}"""
    for i, off in enumerate((0, 1, 2, 3, 4, 5, 6)):
        t += f"""    ldrb r1, [r0, #{off}]
    str r1, [sp, #{8 + 4 * i}]
"""
    for i, st in enumerate((16, 40)):
        t += f"""    {m32('r0', HL + st)}    movs r1, #100
    ldrb r2, [r0, #17]
    cbz r2, fx_{i}
    ldrsh.w r1, [r0, #12]
    lsrs r1, r1, #3
fx_{i}:
    str r1, [sp, #{36 + 4 * i}]
"""
    return t

def fpl_text():
    """After FPX (learn builds): FPL lim=<limit in force L,R> line=<L100 L,R> (0.1 C) trips=<L,R>
    st=<calibration status L,R> res=<last result L,R> (see HL5)."""
    st = "".join(f"""    ldrb r0, [r12, #{16 * i}]
    ldrb r1, [r12, #{16 * i + 9}]
    ldrb r2, [r12, #{16 * i + 1}]
    cmp r0, #1
    it eq
    cmpeq r2, #0
    it eq
    moveq r1, #1
    cmp r0, #2
    it eq
    moveq r1, #3
    str r1, [sp, #{12 + 4 * i}]
    ldrb r1, [r12, #{16 * i + 2}]
    str r1, [sp, #{20 + 4 * i}]
""" for i in (0, 1))
    return f"""    {m32('r12', HL5)}{st}    {m32('r4', HL4 + 16)}    ldrsh.w r0, [r4, #92]
    str r0, [sp]
    ldrh r0, [r4, #46]
    str r0, [sp, #4]
    ldrh r0, [r4, #94]
    str r0, [sp, #8]
    ldrsh.w r1, [r4, #36]
    ldrsh.w r2, [r4, #84]
    ldrsh.w r3, [r4, #44]
    {m32('r0', S_FMT_L)}    bl #0x{PRINTF:08x}
"""

def sdiv(rd, rn, rm):
    """SDIV rd, rn, rm (Cortex-M4 has it; keystone's default CPU doesn't), as raw halfwords."""
    r = lambda x: int(x[1:]) if x[0] == 'r' else {'ip': 12}[x]
    return f"    .short {0xFB90 | r(rn):#06x}, {0xF0F0 | r(rd) << 8 | r(rm):#06x}\n"

def hl4_text():
    """Learned limit: trip detection, the air-following limit, saving, the Z command."""
    side = lambda r, s, base=HL4 + 16: f"""    {m32(r, base)}    movs r12, #48
    mla {r}, {s}, r12, {r}
"""
    return f"""
hl4_init:
    push {{r4, r5, lr}}
    {m32('r4', HL4)}    movs r0, #0
    movs r1, #0
hi4_z:
    str r0, [r4, r1]
    adds r1, #4
    cmp r1, #128
    blo hi4_z
    {m32('r2', HL5)}    movs r1, #0
hi5_z:
    str r0, [r2, r1]
    adds r1, #4
    cmp r1, #192
    blo hi5_z
    {m32('r5', HL4_FL)}    ldr r0, [r5]
    {m32('r1', HL4_REC_MAGIC)}    cmp r0, r1
    bne hi4_m
    mov r0, r5
    movs r1, #16
    bl #0x{CRC32:08x}
    ldr r1, [r5, #16]
    cmp r0, r1
    bne hi4_m
    {m32('r1', HL5)}    ldrb r0, [r5, #12]
    strb r0, [r1, #9]
    ldrb r0, [r5, #13]
    strb r0, [r1, #25]
    ldrb r0, [r5, #14]
    strb r0, [r1, #10]
    ldrb r0, [r5, #15]
    strb r0, [r1, #26]
    ldrsh.w r0, [r5, #4]
    strh r0, [r4, #60]
    ldrsh.w r0, [r5, #6]
    strh r0, [r4, #108]
    ldrh r0, [r5, #8]
    strh r0, [r4, #62]
    ldrh r0, [r5, #10]
    strh r0, [r4, #110]
hi4_m:
    {m32('r0', HL4_MAGIC)}    str r0, [r4]
    pop {{r4, r5, pc}}

hl4_air:
    {m32('r1', AIR_L)}    cmp r0, #0
    beq ha_s
    {m32('r1', AIR_R)}
ha_s:
    ldrb r2, [r1, #0x2B]
    cmp r2, #0
    bne ha_bad
    ldr r0, [r1, #0x60]
    cmp r0, #0
    blt ha_bad
    movw r2, #1500
    cmp r0, r2
    bgt ha_bad
    adds r0, #20
    bx lr
ha_bad:
    mov.w r0, #-1
    bx lr

hl4_eff:
    push {{r4, r5, r6, lr}}
    mov r6, r0
{side('r4', 'r6')}    {m32('r5', HL)}    adds r0, r5, #4
    ldrb r0, [r0, r6]
    movs r3, #0
    cmp r0, #{HL_MIN}
    blo he_nc
    cmp r0, #{HL_MAX}
    bhi he_nc
    movs r1, #10
    mul r3, r0, r1
he_nc:
    {m32('r1', HL5)}    add.w r1, r1, r6, lsl #4
    ldrb r0, [r1]
    cmp r0, #1
    bne he_nl
    movs r3, #0
    ldrb r0, [r1, #1]
    cmp r0, #0
    bne he_nl
    movs r2, #0
    b he_st
he_nl:
    ldrsh.w r2, [r4, #44]
    ldrsh.w r0, [r1, #12]
    cmp r0, #0
    ble he_nt
    cmp r2, #0
    ble he_tu
    cmp r0, r2
    bge he_nt
he_tu:
    mov r2, r0
he_nt:
    cmp r2, #0
    ble he_cap
    push {{r2, r3}}
    mov r0, r6
    bl hl4_air
    pop {{r2, r3}}
    movw r1, #850
    cmp r0, r1
    it lt
    movlt r0, r1
    movw r1, #1000
    cmp r0, r1
    it gt
    movgt r0, r1
    sub r0, r1, r0
    sub r2, r2, r0, asr #2
    lsls r0, r0, #1
    movs r1, #15
{sdiv("r0", "r0", "r1")}    subs r2, r2, r0
    ldrb r0, [r5, #6]
    adds r2, r2, r0
    cmp r3, #0
    beq he_st
    cmp r3, r2
    it lt
    movlt r2, r3
    b he_st
he_cap:
    mov r2, r3
he_st:
    strh r2, [r4, #36]
    pop {{r4, r5, r6, pc}}

hl4_sec:
    push {{r4, r5, r6, r7, r8, r9, r10, r11, lr}}
    sub sp, #16
    mov r6, r0
{side('r4', 'r6')}    {m32('r0', HEAT_T)}    ldrsh.w r7, [r0, r6, lsl #1]
    cmn.w r7, #32768
    bne h4_ok
    movs r0, #0
    strb r0, [r4, #39]
    strb r0, [r4, #33]
    b h4_eff
h4_ok:
    ldrsh.w r1, [r4]
    subs r1, #{HL4_HDECAY}
    cmp r7, r1
    it gt
    movgt r1, r7
    strh r1, [r4]
    mov r0, r6
    bl hl4_air
    {m32('r3', HL4 + 8)}    add.w r3, r3, r6, lsl #1
    ldrsh.w r1, [r3]
    cmp r0, #0
    blt h4_anone
    subs r1, #{HL4_ADECAY}
    cmp r0, r1
    it gt
    movgt r1, r0
    strh r1, [r3]
    sub r1, r1, r0
    b h4_ad
h4_anone:
    movs r1, #0
h4_ad:
    str r1, [sp, #12]
    mov r2, r0
    ldrb r0, [r4, #32]
    adds r1, r4, r0
    strb r2, [r1, #2]
    {m32('r10', HL5 + 96)}    movs r1, #48
    mla r10, r6, r1, r10
    strh.w r7, [r10, r0, lsl #1]
    adds r0, #1
    cmp r0, #{HL4_WIN}
    it hs
    movhs r0, #0
    strb r0, [r4, #32]
    ldrb r0, [r4, #39]
    cmp r0, #{HL4_WIN}
    it lo
    addlo r0, #1
    strb r0, [r4, #39]
    {m32('r2', HEATST)}    ldr r2, [r2]
    add.w r2, r2, r6, lsl #2
    ldr r2, [r2, #0x50]
    ldrb r3, [r4, #38]
    cmp r3, #0
    it ne
    subne r3, #1
    lsr.w r12, r2, #3
    cmp r12, r3
    it hi
    movhi r3, r12
    strb r3, [r4, #38]
    lsls r3, r3, #2
    cmp r2, r3
    ite lo
    movlo r2, #1
    movhs r2, #0
    {m32('r3', HL4 + 12)}    add r3, r3, r6
    ldrb r0, [r3]
    cmp r0, #255
    it lo
    addlo r0, #1
    ldrb r1, [r3, #2]
    cbz r2, h4_c1
    cbnz r1, h4_c1
    movs r0, #0
h4_c1:
    strb r0, [r3]
    strb r2, [r3, #2]
    {m32('r0', RUN)}    ldrb r0, [r0, r6]
    {m32('r1', TIMER0 + 0x38)}    ldr.w r1, [r1, r6, lsl #2]
    ldrb r2, [r4, #33]
    cmp r0, #0
    beq h4_pz
    cmp r1, #{HL4_PMIN}
    blo h4_pz
    cmp r2, #255
    it lo
    addlo r2, #1
    b h4_ps
h4_pz:
    movs r2, #0
h4_ps:
    strb r2, [r4, #33]
    ldrh r0, [r4, #34]
    movw r1, #65535
    cmp r0, r1
    it lo
    addlo r0, #1
    strh r0, [r4, #34]
    ldrb r1, [r4, #39]
    cmp r1, #{HL4_WIN}
    blo h4_eff
    cmp r2, #20
    blo h4_eff
    cmp r0, #60
    blo h4_eff
    ldrsh.w r8, [r10]
    mov.w r9, #0
    movs r3, #2
h4_pk:
    ldrsh.w r1, [r10, r3]
    cmp r1, r8
    itt gt
    movgt r8, r1
    movgt r9, r3
    adds r3, #2
    cmp r3, #{2 * HL4_WIN}
    blo h4_pk
    sub r0, r8, r7
    cmp r0, #{HL4_DROP}
    blt h4_eff
    movw r0, #{HL4_PEAK}
    cmp r8, r0
    blt h4_eff
    ldrsh.w r0, [r4]
    cmp r8, r0
    blt h4_eff
    ldr r0, [sp, #12]
    cmp r0, #{HL4_ADROP}
    bgt h4_eff
    ldrb r0, [r4, #32]
    subs r0, #1
    subs.w r0, r0, r9, lsr #1
    it mi
    addmi r0, #{HL4_WIN}
    cmp r0, #{HL4_WIN - 1}
    bhs h4_eff
    {m32('r1', HL4 + 12)}    ldrb r1, [r1, r6]
    cmp r1, r0
    bls h4_cutok
    subs r1, r1, r0
    cmp r1, #{HL4_CUTWIN}
    bls h4_eff
h4_cutok:
    movs r0, #0
    strh r0, [r4, #34]
    ldrh r0, [r4, #46]
    adds r0, #1
    strh r0, [r4, #46]
    strh r8, [r4, #40]
    mov r0, r6
    bl hl4_air
    cmp r0, #0
    blt h4_abad
    add.w r1, r4, r9, lsr #1
    ldrb r1, [r1, #2]
    subs r1, r1, r0
    sxtb r1, r1
    add.w r9, r0, r1
    b h4_air
h4_abad:
    movw r9, #1000
h4_air:
    strh r9, [r4, #42]
    movw r0, #1000
    sub r0, r0, r9
    add r10, r8, r0, asr #2
    movw r0, #850
    subs.w r0, r9, r0
    it mi
    movmi r0, #0
    cmp r0, #150
    it gt
    movgt r0, #150
    movs r1, #{HL4_GAP}
    muls r0, r1, r0
    movs r1, #150
{sdiv("r0", "r0", "r1")}    sub.w r10, r10, r0
    movw r0, #{HL4_FLOOR}
    cmp r10, r0
    it lt
    movlt r10, r0
    ldrsh.w r11, [r4, #44]
    {m32('r5', HL5)}    add.w r5, r5, r6, lsl #4
    ldrb r0, [r5]
    str r0, [sp, #12]
    cmp r0, #1
    beq h4_learn
    cmp r0, #2
    beq h4_check
    b h4_norm
h4_learn:
    ldrb r0, [r5, #1]
    cmp r0, #0
    beq h4_lfirst
    cmp r11, #0
    ble h4_lset
    sub r0, r11, #{HL4_STEP}
    cmp r10, r0
    it gt
    movgt r10, r0
    movw r0, #{HL4_FLOOR}
    cmp r10, r0
    it lt
    movlt r10, r0
h4_lset:
    strh r10, [r4, #44]
    b h4_keep
h4_lfirst:
    strh r10, [r4, #44]
    movs r0, #1
    strb r0, [r5, #1]
    strb r0, [r5, #2]
    movs r0, #2
    strb r0, [r5, #9]
    movs r0, #0
    strb r0, [r5, #10]
    movs r0, #1
    mov r1, r6
    bl msg_res
    b h4_keep
h4_norm:
    ldrb r0, [r5, #11]
    adds r0, #1
    strb r0, [r5, #11]
    cmp r0, #2
    blo h4_keep
    sub r0, r10, #10
    movw r1, #{HL4_FLOOR}
    cmp r0, r1
    it lt
    movlt r0, r1
    ldrsh.w r1, [r5, #12]
    cmp r1, #0
    ble h4_ntmp
    cmp r0, r1
    bge h4_keep
h4_ntmp:
    strh r0, [r5, #12]
    b h4_keep
h4_check:
    cmp r11, #0
    ble h4_cf
    sub r0, r11, #{HL4_STEP}
    cmp r10, r0
    it gt
    movgt r10, r0
h4_cf:
    movw r0, #{HL4_FLOOR}
    cmp r10, r0
    it lt
    movlt r10, r0
    strh r10, [r4, #44]
    ldrb r0, [r5, #10]
    adds r0, #1
    strb r0, [r5, #10]
    cmp r0, #3
    ite hs
    movhs r1, #6
    movlo r1, #2
    strb r1, [r5, #9]
    ite hs
    movhs r0, #6
    movlo r0, #5
    strb r0, [r5, #2]
    movs r1, #0
    strb r1, [r5]
    mov r1, r6
    bl msg_res
h4_keep:
    {m32('r0', HL4)}    movs r1, #1
    strb r1, [r0, #4]
    str r9, [sp]
    ldrsh.w r0, [r4, #44]
    str r0, [sp, #4]
    str r11, [sp, #8]
    ldrh r2, [r4, #46]
    mov r3, r8
    {m32('r1', S_SIDE)}    add.w r1, r1, r6, lsl #1
    {m32('r0', S_FMT_T)}    bl #0x{PRINTF:08x}
h4_eff:
    mov r0, r6
    bl hl4_eff
    add sp, #16
    pop {{r4, r5, r6, r7, r8, r9, r10, r11, pc}}

hl4_save:
    push {{r4, r5, r6, lr}}
    sub sp, #16
    {m32('r4', HL4)}    movs r0, #0
    strb r0, [r4, #4]
    {m32('r5', HL5 + 44)}    {m32('r0', HL4_REC_MAGIC)}    str r0, [r5]
    ldrh r0, [r4, #60]
    strh r0, [r5, #4]
    ldrh r0, [r4, #108]
    strh r0, [r5, #6]
    ldrh r0, [r4, #62]
    strh r0, [r5, #8]
    ldrh r0, [r4, #110]
    strh r0, [r5, #10]
    {m32('r1', HL5)}    ldrb r0, [r1, #9]
    strb r0, [r5, #12]
    ldrb r0, [r1, #25]
    strb r0, [r5, #13]
    ldrb r0, [r1, #10]
    strb r0, [r5, #14]
    ldrb r0, [r1, #26]
    strb r0, [r5, #15]
    mov r0, r5
    movs r1, #16
    bl #0x{CRC32:08x}
    str r0, [r5, #16]
    cpsid i
    bl #0x{FL_UNLOCK:08x}
    movw r0, #0x1307
    bl #0x{FL_CLEAR:08x}
    {m32('r0', HL4_FL)}    bl #0x{FL_ERASE:08x}
    cmp r0, #0
    bne hs4_done
    movs r6, #0
hs4_loop:
    {m32('r0', HL4_FL)}    add.w r0, r0, r6, lsl #2
    ldr.w r1, [r5, r6, lsl #2]
    bl #0x{FL_WRITE:08x}
    cmp r0, #0
    bne hs4_done
    adds r6, #1
    cmp r6, #5
    blt hs4_loop
hs4_done:
    mov r6, r0
    bl #0x{FL_LOCK:08x}
    cpsie i
    ldrh r0, [r4, #62]
    str r0, [sp]
    ldrh r0, [r4, #110]
    str r0, [sp, #4]
    {m32('r1', HL5)}    ldrb r0, [r1, #9]
    str r0, [sp, #8]
    ldrb r0, [r1, #25]
    str r0, [sp, #12]
    mov r1, r6
    ldrsh.w r2, [r4, #60]
    ldrsh.w r3, [r4, #108]
    {m32('r0', S_FMT_S)}    bl #0x{PRINTF:08x}
    add sp, #16
    pop {{r4, r5, r6, pc}}

go_Z:
    cmp r5, #0
    beq z_ok
    cmp r5, #{HL_MIN}
    blo z_range
    cmp r5, #{HL_MAX}
    bhi z_range
z_ok:
    {m32('r0', HL4)}    ldr r1, [r0]
    {m32('r2', HL4_MAGIC)}    cmp r1, r2
    beq z_m
    bl hl4_init
z_m:
{side('r0', 'r6', HL4 + 16 + 44)}    movs r1, #10
    mul r2, r5, r1
    strh r2, [r0]
    cmp r5, #0
    bne z_keep
    strh r5, [r0, #2]
z_keep:
    {m32('r0', HL5)}    add.w r0, r0, r6, lsl #4
    movs r1, #0
    strb r1, [r0, #10]
    cmp r5, #0
    it ne
    movne r1, #4
    strb r1, [r0, #9]
    {m32('r0', HL4)}    movs r1, #1
    strb r1, [r0, #4]
    mov r0, r6
    bl hl4_eff
    mov r0, r6
    bl hl_one
    movs r0, #{RC_OK}
    mov r1, r5
    bl reply
    b cl_ret
z_range:
{side('r0', 'r6', HL4 + 16 + 44)}    ldrsh.w r1, [r0]
    movs r2, #10
{sdiv("r1", "r1", "r2")}    movs r0, #{RC_RANGE}
    bl reply
    b cl_ret
""" + cal_text()

def cal_text():
    """Calibration: run states, the Y command, the queued start, the choice screen, screen messages."""
    side = lambda r, s, base=HL4 + 16: f"""    {m32(r, base)}    movs r12, #48
    mla {r}, {s}, r12, {r}
"""
    return f"""
msg_res:
    movw r2, #0xFFFF
    b msg_show
msg_tmp:
    movs r2, #{HL5_TMP}
msg_show:
    {m32('r3', HL5)}    strb r0, [r3, #36]
    strb r1, [r3, #37]
    strh r2, [r3, #34]
    movs r2, #0
    strb r2, [r3, #38]
    bx lr

hl5_sec:
    push {{r4, r5, r6, lr}}
    mov r6, r0
    {m32('r5', HL5)}    add.w r5, r5, r6, lsl #4
    {m32('r0', RUN)}    ldrb r0, [r0, r6]
    ldrb r1, [r5, #3]
    strb r0, [r5, #3]
    cmp r0, #0
    beq h5_off
    cmp r1, #0
    bne h5_on
    movs r2, #0
    strh r2, [r5, #4]
    strh r2, [r5, #6]
    strb r2, [r5, #1]
    strb r2, [r5, #2]
    strb r2, [r5]
    strb r2, [r5, #11]
    strh r2, [r5, #12]
    ldrb r4, [r5, #8]
    strb r2, [r5, #8]
    cmp r4, #1
    beq h5_sl
    cmp r4, #2
    bne h5_ret
{side('r0', 'r6', HL4 + 16 + 44)}    ldrsh.w r0, [r0]
    cmp r0, #0
    ble h5_ret
    movs r0, #{M_CHECK}
    b h5_sm
h5_sl:
    movs r0, #{M_LEARN}
h5_sm:
    strb r4, [r5]
    mov r1, r6
    bl msg_tmp
    b h5_ret
h5_on:
    ldrb r2, [r5]
    cmp r2, #0
    beq h5_ret
    ldrh r0, [r5, #6]
    adds r0, #1
    strh r0, [r5, #6]
    mov r0, r6
    bl hl4_air
    movw r1, #{HL5_HOLDAIR}
    cmp r0, r1
    blt h5_nh
    ldrh r0, [r5, #4]
    adds r0, #1
    strh r0, [r5, #4]
h5_nh:
    ldrb r2, [r5]
    ldrh r0, [r5, #4]
    movw r1, #{HL5_HOLD}
    cmp r0, r1
    blo h5_tmo
    cmp r2, #2
    beq h5_pass
    ldrb r0, [r5, #1]
    cmp r0, #0
    bne h5_tmo
{side('r0', 'r6', HL4 + 16 + 44)}    movs r1, #0
    strh r1, [r0]
    movs r1, #5
    strb r1, [r5, #9]
    movs r1, #0
    strb r1, [r5, #10]
    movs r0, #2
    b h5_end
h5_pass:
    movs r1, #4
    strb r1, [r5, #9]
    movs r1, #0
    strb r1, [r5, #10]
    movs r0, #4
h5_end:
    strb r0, [r5, #2]
    movs r1, #0
    strb r1, [r5]
    mov r1, r6
    bl msg_res
    {m32('r0', HL4)}    movs r1, #1
    strb r1, [r0, #4]
    b h5_ret
h5_tmo:
    ldrh r0, [r5, #6]
    movw r1, #{HL5_RUNMAX}
    cmp r0, r1
    blo h5_ret
    ldrb r2, [r5]
    cmp r2, #1
    bne h5_tf
    ldrb r0, [r5, #1]
    cmp r0, #0
    bne h5_t0
h5_tf:
    movs r0, #3
    strb r0, [r5, #2]
    movs r1, #0
    strb r1, [r5]
    mov r1, r6
    bl msg_res
    b h5_ret
h5_t0:
    movs r0, #0
    strb r0, [r5]
    b h5_ret
h5_off:
    movs r0, #0
    strb r0, [r5]
    strb r0, [r5, #11]
    strh r0, [r5, #12]
h5_ret:
    pop {{r4, r5, r6, pc}}

cal_req:
    push {{r4, r5, r6, lr}}
    mov r6, r0
    mov r4, r1
    {m32('r1', RUN)}    ldrb r1, [r1, r6]
    cmp r1, #0
    bne cr_busy
    {m32('r5', HL5)}    ldrb r1, [r5, #32]
    cmp r1, #0
    bne cr_busy
    cmp r4, #2
    bne cr_go
{side('r0', 'r6', HL4 + 16 + 44)}    ldrsh.w r0, [r0]
    cmp r0, #0
    ble cr_noline
    mov r0, r6
    bl hl4_air
    cmp r0, #0
    blt cr_warm
    movw r1, #{HL5_COLD}
    cmp r0, r1
    bge cr_warm
cr_go:
    add.w r3, r5, r6, lsl #4
    strb r4, [r3, #8]
    movs r1, #1
    strb r1, [r5, #32]
    strb r6, [r5, #33]
    movs r0, #{RC_OK}
    pop {{r4, r5, r6, pc}}
cr_busy:
    movs r0, #{RC_BUSY}
    pop {{r4, r5, r6, pc}}
cr_noline:
    movs r0, #{RC_NOLINE}
    pop {{r4, r5, r6, pc}}
cr_warm:
    movs r0, #{RC_WARM}
    pop {{r4, r5, r6, pc}}

cal_clear:
    push {{r4, lr}}
    mov r4, r0
{side('r0', 'r4', HL4 + 16 + 44)}    movs r1, #0
    strh r1, [r0]
    strh r1, [r0, #2]
    {m32('r0', HL5)}    add.w r0, r0, r4, lsl #4
    strb r1, [r0]
    strb r1, [r0, #8]
    strb r1, [r0, #9]
    strb r1, [r0, #10]
    {m32('r0', HL4)}    movs r1, #1
    strb r1, [r0, #4]
    mov r0, r4
    bl hl4_eff
    pop {{r4, pc}}

go_Y:
    cmp r5, #2
    bhi y_range
    {m32('r0', HL4)}    ldr r1, [r0]
    {m32('r2', HL4_MAGIC)}    cmp r1, r2
    beq y_m
    bl hl4_init
y_m:
    cmp r5, #0
    beq y_cancel
    mov r0, r6
    mov r1, r5
    bl cal_req
    mov r1, r5
    bl reply
    b cl_ret
y_cancel:
    {m32('r2', HL5)}    add.w r3, r2, r6, lsl #4
    movs r0, #0
    strb r0, [r3, #8]
    strb r0, [r3]
    ldrb r1, [r2, #33]
    cmp r1, r6
    it eq
    strbeq r0, [r2, #32]
    mov r0, r6
    bl hl4_eff
    mov r0, r6
    bl hl_one
    movs r0, #{RC_OK}
    movs r1, #0
    bl reply
    b cl_ret
y_range:
    movs r0, #{RC_RANGE}
    movs r1, #0
    bl reply
    b cl_ret

q_tick:
    push {{r4, r5, r6, lr}}
    {m32('r4', HL5)}    ldrh r0, [r4, #34]
    cmp r0, #0
    beq qt_nm
    movw r1, #0xFFFF
    cmp r0, r1
    it ne
    subne r0, #1
    strh r0, [r4, #34]
    ldrb r0, [r4, #38]
    cmp r0, #255
    it lo
    addlo r0, #1
    strb r0, [r4, #38]
qt_nm:
    ldrb r0, [r4, #41]
    cmp r0, #0
    beq qt_q
    ldrb r0, [r4, #43]
    adds r0, #1
    strb r0, [r4, #43]
    cmp r0, #{HL5_IDLE}
    blo qt_q
    movs r0, #0
    strb r0, [r4, #41]
    strh r0, [r4, #34]
qt_q:
    ldrb r5, [r4, #32]
    cmp r5, #0
    beq qt_ret
    ldrb r6, [r4, #33]
    cmp r5, #3
    bhs qt_chk
    subs r0, r5, #1
    add.w r0, r6, r0, lsl #1
    {m32('r1', S_Q)}    add.w r1, r1, r0, lsl #4
    ldrb r2, [r1, #15]
    {m32('r3', LINE)}    movs r0, #0
qt_cp:
    ldrb r12, [r1, r0]
    strb r12, [r3, r0]
    adds r0, #1
    cmp r0, r2
    blo qt_cp
    adds r5, #1
    strb r5, [r4, #32]
    {m32('r1', ST)}    movs r0, #0
    strb r0, [r1, #5]
    mov r0, r2
    bl cmd_line
    b qt_ret
qt_chk:
    movs r0, #0
    strb r0, [r4, #32]
    {m32('r0', RUN)}    ldrb r0, [r0, r6]
    cmp r0, #0
    bne qt_ret
    add.w r1, r4, r6, lsl #4
    movs r0, #0
    strb r0, [r1, #8]
qt_ret:
    pop {{r4, r5, r6, pc}}

menu_watch:
    {m32('r1', KIT_CS)}    ldrb r2, [r1, #4]
    {m32('r3', HL5)}    ldrb r12, [r3, #39]
    cmp r2, #3
    bne mw_n
    cmp r0, #3
    beq mw_inc
    movs r12, #0
    strb r12, [r3, #39]
    bx lr
mw_inc:
    cmp r12, #255
    it lo
    addlo r12, #1
    strb r12, [r3, #39]
    bx lr
mw_n:
    cmp r0, #3
    bne mw_ret
    cmp r2, #0
    bne mw_ret
    cmp r12, #{HL5_WIN}
    bhs mw_ret
    ldrb r1, [r1, #6]
    adds r0, r1, #1
    strb r0, [r3, #41]
    movs r0, #0
    strb r0, [r3, #42]
    strb r0, [r3, #43]
    movw r2, #0xFFFF
    movs r0, #{M_LEARN}
    b msg_show
mw_ret:
    bx lr

ch_key:
    {m32('r1', HL4)}    ldr r2, [r1]
    {m32('r3', HL4_MAGIC)}    cmp r2, r3
    bne ck_ret
    {m32('r1', HL5)}    ldrb r2, [r1, #41]
    cmp r2, #0
    beq ck_ret
    push {{r4, r5, r6, lr}}
    mov r4, r1
    subs r6, r2, #1
    movs r3, #0
    strb r3, [r4, #43]
    ldrb r5, [r4, #42]
    tst r0, #1
    bne ck_close
    tst r0, #8
    bne ck_set
    tst r0, #2
    beq ck_dn
    subs r5, #1
    it mi
    movmi r5, #2
    b ck_show
ck_dn:
    tst r0, #4
    beq ck_done
    adds r5, #1
    cmp r5, #3
    it hs
    movhs r5, #0
ck_show:
    strb r5, [r4, #42]
    cmp r5, #0
    ite eq
    moveq r0, #{M_LEARN}
    addne r0, r5, #6
    mov r1, r6
    movw r2, #0xFFFF
    bl msg_show
    b ck_done
ck_set:
    movs r0, #0
    strb r0, [r4, #41]
    cmp r5, #2
    beq ck_clear
    mov r0, r6
    adds r1, r5, #1
    bl cal_req
    cmp r0, #{RC_OK}
    bne ck_ref
    cmp r5, #0
    ite eq
    moveq r0, #{M_LEARN}
    movne r0, #{M_CHECK}
    b ck_msg
ck_ref:
    cmp r0, #{RC_NOLINE}
    beq ck_nl
    cmp r0, #{RC_WARM}
    ite eq
    moveq r0, #{M_WARM}
    movne r0, #{M_BUSY}
    b ck_msg
ck_nl:
    movs r0, #{M_NOLINE}
    b ck_msg
ck_clear:
    mov r0, r6
    bl cal_clear
    movs r0, #{M_CLEAR}
ck_msg:
    mov r1, r6
    bl msg_tmp
    b ck_done
ck_close:
    movs r0, #0
    strb r0, [r4, #41]
    strh r0, [r4, #34]
ck_done:
    movs r0, #0
    {m32('r1', KEY_EV)}    strb r0, [r1]
    pop {{r4, r5, r6, pc}}
ck_ret:
    bx lr

disp_ov:
    {m32('r12', HL5)}    ldrh r1, [r12, #34]
    cmp r1, #0
    beq do_go
    push {{r4, r5}}
    ldrb r2, [r12, #36]
    cmp r2, #1
    blo do_show
    cmp r2, #6
    bhi do_show
    {m32('r1', KIT_CS)}    ldrb r1, [r1, #0x12]
    tst r1, #8
    bne do_skip
do_show:
    add r3, r12, #64
    movs r1, #0
do_cp:
    ldrb r4, [r0, r1]
    strb r4, [r3, r1]
    adds r1, #1
    cmp r1, #20
    blo do_cp
    {m32('r5', S_MSG)}    add.w r5, r5, r2, lsl #3
    movs r1, #0
do_nl:
    ldrb r4, [r5, r1]
    cmp r1, #5
    bne do_g
    ldrb r4, [r12, #37]
    cmp r4, #0
    ite eq
    moveq r4, #{GLYPH['L']}
    movne r4, #{GLYPH['r']}
do_g:
    add r2, r1, #14
    ldrb r0, [r3, r2]
    and r0, r0, #1
    bic r4, r4, #1
    orrs r4, r0
    strb r4, [r3, r2]
    adds r1, #1
    cmp r1, #6
    blo do_nl
    mov r0, r3
do_skip:
    pop {{r4, r5}}
do_go:
    b.w #0x{LCD_SEND:08x}

msg_key:
    {m32('r1', HL4)}    ldr r2, [r1]
    {m32('r3', HL4_MAGIC)}    cmp r2, r3
    bne mk_ret
    {m32('r1', HL5)}    ldrh r2, [r1, #34]
    cmp r2, #0
    beq mk_ret
    ldrb r2, [r1, #36]
    cmp r2, #1
    blo mk_ret
    cmp r2, #6
    bhi mk_ret
    ldrb r2, [r1, #38]
    cmp r2, #10
    blo mk_ret
    movs r2, #0
    strh r2, [r1, #34]
    movs r0, #0
    {m32('r1', KEY_EV)}    strb r0, [r1]
mk_ret:
    bx lr
"""

def hl_text():
    d = HL_DEF
    tune = "".join(f"""go_{L}:
    movs r2, #{off}
    movs r3, #{mx}
    b go_tune
""" for L, off, mx in HL_TUNE)
    if LEARN:
        # the limit in force comes from the HL4 block (0.1 C), not the C byte
        lim_cap = f"""    {m32('r3', HL4 + 16 + 36)}    movs r4, #48
    mla r3, r1, r4, r3
    ldrsh.w r3, [r3]
    cmp r3, #0
    ble hc_ret
"""
        lim_sec = f"""    {m32('r0', HL4 + 16 + 36)}    movs r1, #48
    mla r0, r6, r1, r0
    ldrsh.w r0, [r0]
"""
        tick_sec = f"""    cmp r6, #0
    bne ht_nosec
    {m32('r0', HL4)}    ldr r1, [r0]
    {m32('r2', HL4_MAGIC)}    cmp r1, r2
    beq ht_s4
    bl hl4_init
ht_s4:
    movs r0, #0
    bl hl5_sec
    movs r0, #0
    bl hl4_sec
    movs r0, #1
    bl hl5_sec
    movs r0, #1
    bl hl4_sec
    {m32('r0', HL4)}    ldrb r1, [r0, #4]
    cmp r1, #0
    beq ht_nosec
    bl hl4_save
ht_nosec:
"""
        tick_on = f"""    {m32('r3', HL4 + 16 + 36)}    movs r0, #48
    mla r3, r4, r0, r3
    ldrsh.w r3, [r3]
    cmp r3, #0
    ble ht_off
"""
    else:
        lim_cap = f"""    adds r3, r2, #4
    ldrb r3, [r3, r1]
    cmp r3, #{HL_MIN}
    blo hc_ret
    cmp r3, #{HL_MAX}
    bhi hc_ret
    movs r4, #10
    muls r3, r4, r3
"""
        lim_sec = """    adds r0, r5, #4
    ldrb r0, [r0, r6]
    movs r1, #10
    muls r0, r1, r0
"""
        tick_sec = ""
        tick_on = f"""    adds r3, r5, #4
    ldrb r3, [r3, r4]
    cmp r3, #{HL_MIN}
    blo ht_off
    cmp r3, #{HL_MAX}
    bhi ht_off
"""
    return (hl4_text() if LEARN else "") + f"""
hl_setL:
    movs r1, #0
    b hl_set
hl_setR:
    movs r1, #1
hl_set:
    push {{r4, r5, r6, lr}}
    mov r4, r1
    {m32('r2', HEATST)}    ldr r2, [r2]
    add.w r2, r2, r4, lsl #2
    str r0, [r2, #0x50]
    bl hl_cap
hl_set_capped:
    mov r2, r0
    adds r1, r4, #1
    {m32('r0', TIMER0)}    pop {{r4, r5, r6, lr}}
    b.w #0x{SET_CV:08x}

hl_cap:
    push {{r4, r5}}
    {m32('r2', HL)}    ldr r3, [r2]
    {m32('r12', HL_MAGIC)}    cmp r3, r12
    bne hc_ret
{lim_cap}    movs r4, #24
    mla r4, r1, r4, r2
    adds r4, #16
    {m32('r5', HEAT_T)}    ldrsh.w r5, [r5, r1, lsl #1]
    ldrb r12, [r4, #17]
    cmp r12, #0
    beq hc_s
    ldrsh.w r12, [r4, #14]
    cmp r12, r5
    it gt
    movgt r5, r12
hc_s:
    subs r3, r3, r5
    ble hc_zero
    cmp r3, #{HL_BACK}
    bge hc_pi
    movs r5, #25
    muls r3, r5, r3
hc_tap:
    cmp r0, r3
    ble hc_pi
    ldrb r12, [r4, #17]
    cmp r12, #0
    beq hc_t2
    ldrsh.w r12, [r4, #12]
    cmp r3, r12
    bge hc_t2
    ldrsh.w r12, [r4, #20]
    cmp r3, r12
    it lt
    strhlt r3, [r4, #20]
hc_t2:
    mov r0, r3
hc_pi:
    ldrb r12, [r4, #17]
    cmp r12, #0
    beq hc_ret
    ldrsh.w r12, [r4, #12]
    cmp r0, r12
    it gt
    movgt r0, r12
hc_ret:
    pop {{r4, r5}}
    bx lr
hc_zero:
    movs r3, #0
    b hc_tap

hl_one:
    push {{r4, lr}}
    mov r4, r0
    {m32('r1', HEATST)}    ldr r1, [r1]
    add.w r1, r1, r4, lsl #2
    ldr r0, [r1, #0x50]
    mov r1, r4
    bl hl_cap
    {m32('r1', TIMER0 + 0x38)}    ldr.w r2, [r1, r4, lsl #2]
    cmp r0, r2
    it ne
    strne.w r0, [r1, r4, lsl #2]
    pop {{r4, pc}}

hl_sec:
    push {{r4, r5, r6, r7, r8, lr}}
    mov r6, r0
    {m32('r5', HL)}    movs r4, #24
    mla r4, r6, r4, r5
    adds r4, #16
    {m32('r0', HEAT_T)}    ldrsh.w r7, [r0, r6, lsl #1]
    ldrb r0, [r4, #17]
    cmp r0, #0
    bne hs_go
    strh r7, [r4]
    strh r7, [r4, #2]
    strh r7, [r4, #4]
    strh r7, [r4, #6]
    strh r7, [r4, #18]
    mov.w r0, #51200
    str r0, [r4, #8]
    mov.w r0, #800
    strh r0, [r4, #12]
    strh r7, [r4, #14]
    movs r0, #0
    strb r0, [r4, #16]
    movs r0, #1
    strb r0, [r4, #17]
    mov.w r0, #800
    strh r0, [r4, #20]
hs_go:
    ldrsh.w r0, [r4]
    strh r0, [r4, #18]
    ldrsh.w r0, [r4, #2]
    strh r0, [r4]
    ldrsh.w r0, [r4, #4]
    strh r0, [r4, #2]
    ldrsh.w r0, [r4, #6]
    strh r0, [r4, #4]
    strh r7, [r4, #6]
    ldrsh.w r1, [r4, #18]
    subs r0, r7, r1
    ldrb r1, [r5, #9]
    muls r0, r1, r0
    movs r1, #4
{sdiv("r0", "r0", "r1")}    add r7, r7, r0
    strh r7, [r4, #14]
{lim_sec}    ldrb r1, [r5, #6]
    subs r0, r0, r1
    subs r7, r0, r7
    ldrb r8, [r5, #7]
    cmp r8, #0
    beq hs_full
    ldrb r0, [r4, #16]
    movs r1, #{HL_ENTER}
    cbz r0, hs_th
    mov.w r1, #{HL_EXIT}
hs_th:
    cmp r7, r1
    ble hs_zone
hs_full:
    mov.w r0, #51200
    str r0, [r4, #8]
    movs r0, #0
    strb r0, [r4, #16]
    mov.w r0, #800
    strh r0, [r4, #12]
    b hs_done
hs_zone:
    ldr r0, [r4, #8]
    ldrb r1, [r4, #16]
    cmp r1, #0
    bne hs_in
    ldrb r1, [r5, #10]
    lsls r1, r1, #9
    cmp r0, r1
    it gt
    movgt r0, r1
    movs r1, #1
    strb r1, [r4, #16]
hs_in:
    ldrb r1, [r5, #8]
    cmp r1, #0
    bne hs_int
    movs r0, #0
    b hs_cap
hs_int:
    mul r2, r7, r8
    lsls r2, r2, #8
    movs r3, #5
    muls r1, r3, r1
{sdiv("r2", "r2", "r1")}    cmp r2, #0
    ble hs_add
    {m32('r3', HEATST)}    ldr r3, [r3]
    add.w r3, r3, r6, lsl #2
    ldr r3, [r3, #0x50]
    ldrsh.w r1, [r4, #12]
    cmp r3, r1
    ble hs_clamp
hs_add:
    add r0, r0, r2
hs_clamp:
    ldrsh.w r1, [r4, #20]
    lsls r1, r1, #6
    cmp r0, r1
    it gt
    movgt r0, r1
    cmp r0, #0
    it lt
    movlt r0, #0
    mov.w r1, #51200
    cmp r0, r1
    it gt
    movgt r0, r1
hs_cap:
    str r0, [r4, #8]
    asrs r0, r0, #6
    mul r1, r7, r8
    lsls r1, r1, #2
    movs r2, #5
{sdiv("r1", "r1", "r2")}    add r0, r0, r1
    cmp r0, #0
    it lt
    movlt r0, #0
    mov.w r1, #800
    cmp r0, r1
    it gt
    movgt r0, r1
    strh r0, [r4, #12]
hs_done:
    mov.w r0, #800
    strh r0, [r4, #20]
    pop {{r4, r5, r6, r7, r8, pc}}

hl_tick:
    push {{r4, r5, r6, lr}}
    {m32('r5', HL)}    ldr r3, [r5]
    {m32('r12', HL_MAGIC)}    cmp r3, r12
    bne ht_done
    ldrb r6, [r5, #11]
    adds r6, #1
    cmp r6, #10
    it hs
    movhs r6, #0
    strb r6, [r5, #11]
{tick_sec}    movs r4, #0
ht_loop:
{tick_on}    cmp r6, #0
    bne ht_one
    mov r0, r4
    bl hl_sec
ht_one:
    mov r0, r4
    bl hl_one
    b ht_next
ht_off:
    movs r0, #24
    mla r0, r4, r0, r5
    movs r1, #0
    strb r1, [r0, #33]
ht_next:
    adds r4, #1
    cmp r4, #2
    blo ht_loop
ht_done:
    pop {{r4, r5, r6, pc}}

hl_defaults:
    {m32('r0', HL)}    movs r1, #{HL_LIMITS[0]}
    strb r1, [r0, #4]
    movs r1, #{HL_LIMITS[1]}
    strb r1, [r0, #5]
    movs r1, #0
    strb r1, [r0, #11]
    strb r1, [r0, #33]
    strb r1, [r0, #57]
    movs r1, #{d['off']}
    strb r1, [r0, #6]
    movs r1, #{d['kp']}
    strb r1, [r0, #7]
    movs r1, #{d['ti']}
    strb r1, [r0, #8]
    movs r1, #{d['lead']}
    strb r1, [r0, #9]
    movs r1, #{d['start']}
    strb r1, [r0, #10]
    {m32('r1', HL_MAGIC)}    str r1, [r0]
    bx lr

go_C:
    cmp r5, #0
    beq c_set
    cmp r5, #{HL_MIN}
    blo c_range
    cmp r5, #{HL_MAX}
    bhi c_range
c_set:
    {m32('r0', HL)}    {m32('r1', HL_MAGIC)}    ldr r2, [r0]
    cmp r2, r1
    beq c_m
    bl hl_defaults
    {m32('r0', HL)}
c_m:
    adds r1, r0, #4
    strb r5, [r1, r6]
{"    mov r0, r6" + chr(10) + "    bl hl4_eff" + chr(10) if LEARN else ""}    mov r0, r6
    bl hl_one
    movs r0, #{RC_OK}
    mov r1, r5
    bl reply
    b cl_ret
c_range:
    {m32('r0', HL + 4)}    ldrb r1, [r0, r6]
    movs r0, #{RC_RANGE}
    bl reply
    b cl_ret

{tune}go_tune:
    {m32('r0', HL)}    {m32('r1', HL_MAGIC)}    ldr r12, [r0]
    cmp r12, r1
    beq gt_ok
    push {{r2, r3}}
    bl hl_defaults
    pop {{r2, r3}}
    {m32('r0', HL)}
gt_ok:
    cmp r5, r3
    bhi gt_range
    strb r5, [r0, r2]
    movs r0, #{RC_OK}
    mov r1, r5
    bl reply
    b cl_ret
gt_range:
    ldrb r1, [r0, r2]
    movs r0, #{RC_RANGE}
    bl reply
    b cl_ret
"""

def asm_text(maxc, hl=False):
    _layout(hl)
    return f"""
cmd_ui:
    push {{r4, r5, r6, lr}}
{("    " + m32('r5', KIT_CS) + "    ldrb r5, [r5, #4]" + chr(10)) if hl and LEARN else ""}    bl #0x{UI_ORIG:08x}
    {m32('r4', ST)}    ldr r0, [r4]
    {m32('r1', MAGIC)}    cmp r0, r1
    bne cu_init
    {m32('r0', DMA0)}    ldr r0, [r0, #0x58]
    tst r0, #1
    bne cu_ready
cu_init:
    bl ctl_init
cu_ready:
{("    mov r0, r5" + chr(10) + "    bl menu_watch" + chr(10) + "    bl q_tick" + chr(10)) if hl and LEARN else ""}    bl rx_poll
{"    bl hl_tick" if hl else ""}
    ldrb r0, [r4, #9]
    adds r0, #1
    cmp r0, #{FPX_TICKS}
    bhs cu_fpx
    strb r0, [r4, #9]
    pop {{r4, r5, r6, pc}}
cu_fpx:
    movs r0, #0
    strb r0, [r4, #9]
    bl fpx_print
    pop {{r4, r5, r6, pc}}

ctl_init:
    push {{r4, lr}}
    {m32('r4', ST)}    {m32('r0', DMA0)}    movs r1, #0
    str r1, [r0, #0x58]
    {m32('r2', RCU_AHB)}    ldr r1, [r2]
    orr r1, r1, #1
    str r1, [r2]
    {m32('r2', USART0)}    ldr r1, [r2]
    ldr r1, [r2, #4]
    ldr r1, [r2, #0x14]
    orr r1, r1, #0x40
    str r1, [r2, #0x14]
    adds r1, r2, #4
    str r1, [r0, #0x60]
    {m32('r1', RXBUF)}    str r1, [r0, #0x64]
    mov.w r1, #{RXLEN}
    str r1, [r0, #0x5c]
    movs r1, #0xa1
    str r1, [r0, #0x58]
    movs r1, #0
    str r1, [r4, #4]
    str r1, [r4, #8]
    {m32('r1', MAGIC)}    str r1, [r4]
{hl_init_text() if hl else ""}    pop {{r4, pc}}

rx_poll:
    push {{r4, r5, r6, lr}}
    {m32('r4', ST)}    {m32('r0', DMA0)}    ldr r5, [r0, #0x5c]
    rsb r5, r5, #{RXLEN}
    and r5, r5, #{RXLEN - 1}
rp_loop:
    ldrb r0, [r4, #4]
    cmp r0, r5
    beq rp_done
    {m32('r1', RXBUF)}    ldrb r2, [r1, r0]
    adds r0, #1
    and r0, r0, #{RXLEN - 1}
    strb r0, [r4, #4]
    ldrb r3, [r4, #5]
    {m32('r1', LINE)}    cmp r2, #0x21
    beq rp_start
    cmp r2, #10
    beq rp_eol
    cmp r2, #13
    beq rp_eol
    cmp r3, #0
    beq rp_loop
    cmp r3, #{LINEMAX}
    bhs rp_drop
    strb r2, [r1, r3]
    adds r3, #1
    strb r3, [r4, #5]
    b rp_loop
rp_drop:
    movs r3, #0
    strb r3, [r4, #5]
    b rp_loop
rp_start:
    strb r2, [r1]
    movs r3, #1
    strb r3, [r4, #5]
    b rp_loop
rp_eol:
    cmp r3, #0
    beq rp_loop
    movs r2, #0
    strb r2, [r4, #5]
    mov r0, r3
    bl cmd_line
rp_done:
    pop {{r4, r5, r6, pc}}

hexn:
    subs r0, #0x30
    cmp r0, #10
    blo hn_ok
    subs r0, #7
    cmp r0, #10
    blo hn_bad
    cmp r0, #15
    bhi hn_bad
hn_ok:
    bx lr
hn_bad:
    movs r0, #0xff
    bx lr

step:
    push {{r4, lr}}
    {m32('r4', ST)}    strb r0, [r4, #6]
    blx r1
    movs r0, #0
    strb r0, [r4, #6]
    pop {{r4, pc}}

cmd_line:
    push {{r3, r4, r5, r6, r7, r8, r9, r10, r11, lr}}
    mov r8, r0
    {m32('r4', LINE)}    cmp r8, #7
    blo cl_ret
    cmp r8, #9
    bhi cl_ret
    sub r9, r8, #3
    ldrb r0, [r4, r9]
    cmp r0, #0x2a
    bne cl_ret
    movs r5, #0
    movs r3, #1
cl_x:
    cmp r3, r9
    bhs cl_xd
    ldrb r0, [r4, r3]
    eors r5, r0
    adds r3, #1
    b cl_x
cl_xd:
    add r0, r9, #1
    ldrb r0, [r4, r0]
    bl hexn
    cmp r0, #15
    bhi cl_ret
    mov r10, r0
    add r0, r9, #2
    ldrb r0, [r4, r0]
    bl hexn
    cmp r0, #15
    bhi cl_ret
    orr r0, r0, r10, lsl #4
    cmp r0, r5
    bne cl_ret
    movs r0, #0
    strb r0, [r4, r9]
    ldrb r0, [r4, #1]
    cmp r0, #0x4c
    beq cl_l
    cmp r0, #0x52
    bne cl_ret
    movs r6, #1
    b cl_side
cl_l:
    movs r6, #0
cl_side:
    ldrb r7, [r4, #2]
    movs r5, #0
    movs r3, #3
cl_n:
    cmp r3, r9
    bhs cl_nd
    ldrb r0, [r4, r3]
    subs r0, #0x30
    cmp r0, #9
    bhi cl_ret
    movs r1, #10
    mla r5, r5, r1, r0
    adds r3, #1
    b cl_n
cl_nd:
{"".join(f"    cmp r7, #{ord(L):#x}" + chr(10) + f"    beq go_{L}" + chr(10) for L in "C" + "".join(t[0] for t in HL_TUNE) + ("ZY" if LEARN else "")) if hl else ""}    {m32('r0', MENU)}    ldrb r0, [r0]
    cmp r0, #6
    bne cl_busy
    {m32('r0', CALST)}    ldrb r0, [r0]
    cmp r0, #0
    bne cl_busy
    {m32('r11', ST)}    {m32('r0', SEL)}    ldrb r10, [r0]
    strb r6, [r0]
    movs r0, #1
    strb r0, [r11, #7]
    movs r0, #0
    strb r0, [r11, #8]
    cmp r7, #0x54
    beq go_T
    cmp r7, #0x48
    beq go_H
    cmp r7, #0x41
    beq go_A
    cmp r7, #0x4d
    beq go_M
    cmp r7, #0x53
    beq go_S
    movs r0, #{RC_CMD}
    movs r1, #0
cl_fin:
    mov r8, r0
    mov r9, r1
    movs r0, #0
    strb r0, [r11, #6]
    strb r0, [r11, #7]
    {m32('r0', SEL)}    strb r10, [r0]
    ldrb r0, [r11, #8]
    cmp r0, #0
    beq cl_nosave
    movs r0, #0
    strb r0, [r11, #8]
    ldr r0, [r11, #0xc]
    bl #0x{SV_HOOK:08x}
cl_nosave:
    mov r0, r8
    mov r1, r9
    bl reply
cl_ret:
    pop {{r3, r4, r5, r6, r7, r8, r9, r10, r11, pc}}
cl_busy:
    movs r0, #{RC_BUSY}
    movs r1, #0
    bl reply
    b cl_ret
x_range:
    movs r0, #{RC_RANGE}
    movs r1, #0
    b cl_fin

go_T:
    cmp r5, #40
    blo x_range
    cmp r5, #{maxc}
    bhi x_range
    {m32('r8', PAIRC)}    add r8, r8, r6, lsl #1
    {m32('r7', REC + 3)}    movs r0, #5
    mla r7, r6, r0, r7
    ldrb r0, [r8]
    cmp r0, r5
    beq t_ok
    ite lo
    movlo r9, #2
    movhs r9, #4
    movs r4, #0
t_loop:
    ldrb r0, [r7]
    str r0, [sp]
    mov r0, r9
    {m32('r1', H_TEMP | 1)}    bl step
    ldrb r0, [r8]
    cmp r0, r5
    beq t_ok
    ldrb r0, [r7]
    ldr r1, [sp]
    cmp r0, r1
    beq t_lim
    ldrb r0, [r8]
    cmp r9, #2
    bne t_dn
    cmp r0, r5
    bhi t_lim
    b t_next
t_dn:
    cmp r0, r5
    blo t_lim
t_next:
    adds r4, #1
    cmp r4, #200
    blo t_loop
t_lim:
    movs r0, #{RC_LIMIT}
    ldrb r1, [r8]
    b cl_fin
t_ok:
    movs r0, #{RC_OK}
    mov r1, r5
    b cl_fin

go_H:
    cmp r5, #1
    blo x_range
    cmp r5, #96
    bhi x_range
    {m32('r8', CNT)}    add r8, r8, r6, lsl #2
    {m32('r9', AOF)}    add r9, r9, r6
    ldrb r0, [r9]
    cmp r0, #0
    beq h_noao
    movs r0, #4
    {m32('r1', H_TIME | 1)}    bl step
    ldrb r0, [r9]
    cmp r0, #0
    bne h_fail
h_noao:
    movw r1, #1800
    mul r0, r5, r1
    str r0, [r11, #0x10]
    movs r4, #0
h_loop:
    ldr r0, [r8]
    ldr r1, [r11, #0x10]
    cmp r0, r1
    beq h_ok
    str r0, [sp]
    ite lo
    movlo r0, #2
    movhs r0, #4
    {m32('r1', H_TIME | 1)}    bl step
    ldrb r0, [r9]
    cmp r0, #0
    bne h_fail
    ldr r0, [r8]
    ldr r1, [sp]
    cmp r0, r1
    beq h_fail
    adds r4, #1
    cmp r4, #200
    blo h_loop
h_fail:
    movs r0, #{RC_FAIL}
    ldr r2, [r8]
    movs r1, #0
hf_div:
    cmp r2, #1800
    blo cl_fin
    sub r2, r2, #1800
    adds r1, #1
    b hf_div
h_ok:
    movs r0, #{RC_OK}
    mov r1, r5
    b cl_fin

go_A:
    cmp r5, #1
    bhi x_range
    {m32('r8', CNT)}    add r8, r8, r6, lsl #2
    {m32('r9', AOF)}    add r9, r9, r6
    cmp r5, #0
    beq a_off
    ldrb r0, [r9]
    cmp r0, #0
    bne a_ok
    {m32('r0', REC + 3)}    movs r1, #5
    mla r0, r6, r1, r0
    ldrb r0, [r0]
    {m32('r1', REC)}    ldrb r1, [r1]
    cmp r1, #0
    ite eq
    moveq r1, #{ob.AO_CAP}
    movne r1, #{ob.AO_CAP_F}
    cmp r0, r1
    bhi a_cap
    movs r4, #0
a_loop:
    ldr r0, [r8]
    str r0, [sp]
    movs r0, #2
    {m32('r1', H_TIME | 1)}    bl step
    ldrb r0, [r9]
    cmp r0, #0
    bne a_ok
    ldr r0, [r8]
    ldr r1, [sp]
    cmp r0, r1
    bls a_fail
    adds r4, #1
    cmp r4, #120
    blo a_loop
a_fail:
    movs r0, #{RC_FAIL}
    ldrb r1, [r9]
    b cl_fin
a_cap:
    movs r0, #{RC_CAP}
    movs r1, #0
    b cl_fin
a_off:
    ldrb r0, [r9]
    cmp r0, #0
    beq a_ok
    movs r0, #4
    {m32('r1', H_TIME | 1)}    bl step
    ldrb r0, [r9]
    cmp r0, #0
    bne a_fail
a_ok:
    movs r0, #{RC_OK}
    ldrb r1, [r9]
    b cl_fin

go_M:
    cmp r5, #1
    blo x_range
    cmp r5, #9
    bhi x_range
    {m32('r8', REC + 4)}    movs r0, #5
    mla r8, r6, r0, r8
    movs r4, #0
m_loop:
    ldrb r0, [r8]
    cmp r0, r5
    beq m_ok
    movs r0, #4
    {m32('r1', H_MAT | 1)}    bl step
    adds r4, #1
    cmp r4, #10
    blo m_loop
    movs r0, #{RC_FAIL}
    ldrb r1, [r8]
    b cl_fin
m_ok:
    movs r0, #{RC_OK}
    mov r1, r5
    b cl_fin

go_S:
    cmp r5, #1
    bhi x_range
    {m32('r8', RUN)}    add r8, r8, r6
    {m32('r9', REC + 5)}    movs r0, #5
    mla r9, r6, r0, r9
    ldrb r0, [r8]
    cmp r5, #0
    beq s_stop
    cmp r0, #0
    bne s_ok
    {m32('r0', FLAG_AE)}    movs r1, #1
    strb r1, [r0, r6]
    {m32('r0', TICK1S)}    movs r1, #0
    str r1, [r0]
    ldrb r0, [r9]
    movw r1, #1800
    mul r0, r0, r1
    {m32('r1', CNT)}    str.w r0, [r1, r6, lsl #2]
    {m32('r0', PAIRC)}    ldrb.w r0, [r0, r6, lsl #1]
    strb r0, [r8]
    b s_ok
s_stop:
    cmp r0, #0
    beq s_ok
    {m32('r0', FLAG_AE)}    movs r1, #1
    strb r1, [r0, r6]
    ldrb r0, [r9]
    movw r1, #1800
    mul r0, r0, r1
    {m32('r1', CNT)}    str.w r0, [r1, r6, lsl #2]
    movs r0, #0
    strb r0, [r8]
    {m32('r1', RUNBLK)}    movs r0, #0x81
    bl #0x{NOTIFY:08x}
s_ok:
    movs r0, #{RC_OK}
    ldrb r1, [r8]
    cmp r1, #0
    it ne
    movne r1, #1
    b cl_fin

reply:
    push {{r4, lr}}
    mov r3, r1
    {m32('r2', S_RES)}    add r2, r2, r0, lsl #3
    {m32('r1', LINE + 1)}    {m32('r0', S_FMT_R)}    bl #0x{PRINTF:08x}
    pop {{r4, pc}}

fpx_print:
    push {{r4, lr}}
    sub sp, #{48 if hl else 8}
    {m32('r4', REC)}    ldrb r0, [r4, #10]
    str r0, [sp]
    ldrb r0, [r4]
    str r0, [sp, #4]
{fpx_hl_text() if hl else ""}    ldrb r1, [r4, #4]
    ldrb r2, [r4, #9]
    ldrb r3, [r4, #5]
    {m32('r0', S_FMT_X)}    bl #0x{PRINTF:08x}
{fpl_text() if hl and LEARN else ""}    add sp, #{48 if hl else 8}
    pop {{r4, pc}}
{hl_text() if hl else ""}
ks_hook:
    {m32('r3', ST)}    ldrb r0, [r3, #6]
    cmp r0, #0
    beq ks_orig
    bx lr
{KS_LEARN if hl and LEARN else KS_PLAIN}
sv_hook:
    {m32('r1', ST)}    ldrb r2, [r1, #7]
    cmp r2, #0
    beq sv_orig
    movs r2, #1
    strb r2, [r1, #8]
    str r0, [r1, #0xc]
    movs r0, #0
    bx lr
sv_orig:
    cmp r0, #0
    bne sv_go
    movs r0, #1
    bx lr
sv_go:
    b.w #0x{SV_HOOK + 8:08x}
"""

LABELS = ('cmd_ui', 'ks_hook', 'sv_hook')
HL_LABELS = ('hl_setL', 'hl_setR')

# Boot line. The factory prints  printf("Software version: V%d.%d.%d, Date:%s\r\n", 0, 1, 2, "Nov 14 2025")
# 3 s after power-up (0x080045F8 - 0x08004604). The date text (12 bytes at 0x08004904) is followed
# directly by the template (39 bytes at 0x08004910). The template's adr (0x08004602) is moved back
# 12 bytes so the template starts at 0x08004904 and has all 51 bytes; the new line has no % fields,
# so the numbers and pointer printf is still handed are unused. Factory version: V0.1.2, Nov 14 2025.
VER_AT = 0x08004904
VER_ORIG = b'Nov 14 2025\0' + b'Software version: V%d.%d.%d, Date:%s\r\n\0'
VER_ADR = 0x08004602
VER_ADR_ORIG, VER_ADR_NEW = bytes.fromhex('c3a0'), bytes.fromhex('c0a0')   # adr r0, 0x08004910 -> 0x08004904
NAME, VERSION = 'X4L Dry Harder', '1.1'     # raise VERSION for every firmware you give to anyone

KS_PLAIN = f"""ks_orig:
    push.w {{r4, r5, r6, r7, r8, r9, r10, r11, lr}}
    b.w #0x{KS_HOOK + 4:08x}
"""
KS_LEARN = f"""ks_orig:
    push {{r4, lr}}
    bl ks_real
    cmp r0, #0
    beq ks_r
    bl ch_key
    cmp r0, #0
    beq ks_r
    bl msg_key
ks_r:
    pop {{r4, pc}}
ks_real:
    push.w {{r4, r5, r6, r7, r8, r9, r10, r11, lr}}
    b.w #0x{KS_HOOK + 4:08x}
"""

def boot_line(maxc, hl=False):
    return (f"{NAME} {VERSION}" + (f" {maxc}C" if maxc != 100 else "")).encode()

def build_tags(hl=False):
    return b'+stat+ctl' + ((b'+hl41' if LEARN else b'+hl32') if hl else b'')

def version_bytes(maxc, hl=False):
    b = boot_line(maxc, hl) + b'\r\n\0' + build_tags(hl) + b'\0'     # printed up to the first zero
    assert b'%' not in b and len(b) <= len(VER_ORIG), b
    return b.ljust(len(VER_ORIG), b'\0')

def image_maxc(img):
    """Heat level of the image: the temperature screen's Celsius ceiling (movs r2, #max at 0x0800531C)."""
    a = 0x0800531C - 0x08000000
    assert img[a + 1] == 0x22, img[a:a + 2].hex()
    return img[a]

def assemble(maxc, hl=False):
    asm = asm_text(maxc, hl)
    names = LABELS + (HL_LABELS if hl else ()) + (('disp_ov',) if hl and LEARN else ())
    tail = "\n.align 2\n" + "".join(f".word {n}\n" for n in names)
    full = compiled.asm(asm + tail, CODE)
    tab = struct.unpack(f'<{len(names)}I', full[-4 * len(names):])
    labels = {n: v & ~1 for n, v in zip(names, tab)}
    code = ob.fix_abs_branches(compiled.asm(asm, CODE), CODE, asm)
    return code, labels, asm

def strings(hl=False):
    _layout(hl)
    out = bytearray(b'\0' * ((0x270 if LEARN else 0xE0) if hl else 0xA0))
    if hl and LEARN:
        for addr, s in ((S_FMT_T, FMT_T), (S_FMT_S, FMT_S), (S_FMT_L, FMT_L), (S_SIDE, "L\0R")):
            b = s.encode() + b'\0'; o = addr - STRS
            assert len(b) <= 0x40, s
            out[o:o + len(b)] = b
        for i, (cmd, n) in enumerate((('T', 100), ('S', 1))):       # q_tick: step 1 / 2, left / right
            for side in (0, 1):
                ln = frame('LR'[side], cmd, n).rstrip(b'\n'); o = S_Q - STRS + 16 * (2 * i + side)
                assert 7 <= len(ln) <= 9
                out[o:o + len(ln)] = ln; out[o + 15] = len(ln)
        for i, t in enumerate(MSG_TEXT):
            o = S_MSG - STRS + 8 * i
            assert len(t) <= 5
            out[o:o + 6] = bytes(GLYPH[c] for c in t.ljust(6))
    for addr, s in ((S_FMT_R, FMT_R), (S_FMT_X, FMT_XH if hl else FMT_X)):
        b = s.encode() + b'\0'; o = addr - STRS
        assert len(b) <= S_RES - S_FMT_X if addr == S_FMT_X else len(b) <= 0x20, s
        out[o:o + len(b)] = b
    for i, r in enumerate(RC if hl and LEARN else RC[:7]):
        b = r.encode() + b'\0'; assert len(b) <= 8
        o = S_RES - STRS + 8 * i; out[o:o + len(b)] = b
    return bytes(out)

def hl4_record(lines=(0, 0), trips=(0, 0), status=None, fails=(0, 0)):
    """The 20-byte flash record at HL4_FL: learned L100 per side (0.1 C, 0 = none), trip counts,
    calibration status (default: 4 verified where a line is given, else 0) and failed checks."""
    if status is None: status = tuple(4 if v else 0 for v in lines)
    b = struct.pack('<IhhHHBBBB', HL4_REC_MAGIC, *lines, *trips, *status, *fails)
    c = 0xFFFFFFFF                     # the factory crc32 (0x080039A4): 0x04C11DB7, MSB first, no final XOR
    for x in b:
        c ^= x << 24
        for _ in range(8): c = ((c << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if c & 0x80000000 else (c << 1) & 0xFFFFFFFF
    return b + struct.pack('<I', c)

def set_learn(on):
    """learn=True: the learned-limit build ('+hl41'). Sets the globals the asm text reads."""
    global LEARN, HL_MAGIC
    LEARN = bool(on)
    HL_MAGIC = 0x30344C48 if LEARN else 0x32334C48

def apply(img, hl=False, limits=(0, 0), learn=False, preload=None):
    """Add the commands to an image that already has the status output (dryer_status.apply).
    hl=True also adds the per-chamber heater limit (C command, hl= in FPX); limits = the limits
    (L, R, in C, 0 = none) the dryer starts with at power-up.
    learn=True (needs hl): each chamber learns its heater's cutoff from trips (see HL4 above).
    preload=(L100 L, R in 0.1 C) writes learned lines (status verified) into the image's record page, or
    preload=((L, R), trips, status, fails) a whole record; None leaves it blank."""
    global HL_LIMITS
    assert all(v == 0 or HL_MIN <= v <= HL_MAX for v in limits), limits
    assert hl or limits == (0, 0), "limits need hl=True"
    assert hl or not learn, "learn needs hl=True"
    set_learn(learn)
    HL_LIMITS = tuple(limits)
    img = bytearray(img)
    hk = us.HOOK - 0x08000000
    assert bytes(img[hk:hk + 4]) == ob.enc_branch(us.HOOK, us.CODE, True), "needs the status output first"
    maxc = image_maxc(img)
    code, labels, _ = assemble(maxc, hl)
    s = strings(hl)
    _layout(hl)
    assert len(code) <= STRS - CODE, len(code)
    o, so = CODE - 0x08000000, STRS - 0x08000000
    assert all(x == 0xFF for x in img[o:so + len(s)]), "cave at 0x08008000 not blank"
    assert so + len(s) <= 0x0801F000 - 0x08000000
    img[o:o + len(code)] = code
    img[so:so + len(s)] = s
    for site, orig, label, link in ((UI_HOOK, ob.enc_branch(UI_HOOK, UI_ORIG, True), 'cmd_ui', True),
                                    (KS_HOOK, bytes.fromhex(KS_BYTES), 'ks_hook', False),
                                    (SV_HOOK, bytes.fromhex(SV_BYTES), 'sv_hook', False)):
        a = site - 0x08000000
        assert bytes(img[a:a + 4]) == orig, (hex(site), img[a:a + 4].hex())
        img[a:a + 4] = ob.enc_branch(site, labels[label], link)
    if hl:
        for site, label in ((SET_L, 'hl_setL'), (SET_R, 'hl_setR')):
            a = site - 0x08000000
            assert bytes(img[a:a + 4]).hex() == SET_BYTES[site], (hex(site), img[a:a + 4].hex())
            img[a:a + 4] = ob.enc_branch(site, labels[label], False)
    v, ad = VER_AT - 0x08000000, VER_ADR - 0x08000000
    assert bytes(img[v:v + len(VER_ORIG)]) == VER_ORIG and bytes(img[ad:ad + 2]) == VER_ADR_ORIG, "boot line not the factory's"
    img[v:v + len(VER_ORIG)] = version_bytes(maxc, hl)
    img[ad:ad + 2] = VER_ADR_NEW
    if learn:
        p = HL4_FL - 0x08000000
        assert all(x == 0xFF for x in img[p:p + 0x800]), "learned-limit page not blank"
        if preload:
            r = hl4_record(*preload) if isinstance(preload[0], (tuple, list)) else hl4_record(preload)
            img[p:p + len(r)] = r
        a = KIT_DH_GO - 0x08000000                 # screen messages: the base screen hook's last branch
        assert bytes(img[a:a + 4]) == ob.enc_branch(KIT_DH_GO, LCD_SEND, False), img[a:a + 4].hex()
        img[a:a + 4] = ob.enc_branch(KIT_DH_GO, labels['disp_ov'], False)
    set_learn(False)
    return fan_fix.apply(preset_hours.apply(img))

def frame(side, cmd, n):
    """The command line a controller sends, e.g. frame('L', 'T', 85) -> b'!LT85*15\\n'."""
    body = f"{side}{cmd}{n}"
    x = 0
    for c in body.encode(): x ^= c
    return f"!{body}*{x:02X}\n".encode()

if __name__ == '__main__':
    import verify_asm
    code, labels, asm = assemble(100)
    errs, _ = verify_asm.check(asm, CODE)
    print(len(code), 'bytes of code,', {k: hex(v) for k, v in labels.items()}, 'branch errors:', errs)
    print(frame('L', 'T', 85))
