/* X4L: Dry Harder - MIT license (see LICENSE)
 * The main firmware's side of wireless updates. Added to a finished image by update_command.py, which
 * passes in the addresses. Formats and rules: update-format.md.
 *   !LU1  restart into the updater (only while the dryer is idle and cool)
 *   !LU0  is there an updater, and is this firmware on trial? Changes nothing
 *   !LV0  which firmware is this? Answers with the startup line's text, as "FPV ...". Changes nothing
 *   and the "passed" entry, once new firmware has run for 60 s and answered a command
 * Never touches a heater, a setting or any flash but one 16-byte entry in the update record. */
#include <stdint.h>
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32;
#define R(a) (*(volatile u32 *)(a))
#define B(a) (*(volatile u8 *)(a))

typedef struct { u32 seq; u8 kind, count; u16 zero; u32 fw, crc; } entry;
#define REC_A   0x0801D800u
#define REC_END 0x0801E800u
#define PAGE    0x800u
enum { START = 3, PASSED = 4 };
enum { OK = 0, BUSY = 1, FAIL = 4 };                    /* places in the firmware's list of result words */

typedef struct { u32 ticks; u8 replied, answered, done; } state;
#define S ((volatile state *)0x20002040u)               /* reset at every start, before its first use */
#define MAIL ((volatile u32 *)0x20002000u)

void tick(void); void command(u32 len); void reply_seen(void);
__attribute__((section(".vectors"), used)) void (*const table[3])(void) = { tick, (void (*)(void))command, reply_seen };

#define ui_tick   ((void (*)(void))(UI_TICK | 1))
#define cmd_line  ((void (*)(u32))(CMD_LINE | 1))
#define reply     ((void (*)(u32, u32))(REPLY | 1))
#define print     ((int (*)(const char *, ...))(PRINTF | 1))

static u32 crc12(const void *p)
{
    const u8 *b = p; u32 c = 0xFFFFFFFFu;
    for (int n = 0; n < 12; n++) {
        c ^= (u32)b[n] << 24;
        for (int i = 0; i < 8; i++) c = (c & 0x80000000u) ? (c << 1) ^ 0x04C11DB7u : c << 1;
    }
    return c;
}
static int blank(u32 a, u32 end)
{
    for (; a < end; a += 4) if (R(a) != 0xFFFFFFFFu) return 0;
    return 1;
}
static int program(u32 a, const u32 *w)
{
    int ok = 1;
    R(0x40022004) = 0x45670123u; R(0x40022004) = 0xCDEF89ABu;
    R(0x4002200C) = 0x34;                               /* clear old results */
    R(0x40022010) = 1;
    for (int i = 0; i < 4; i++) {
        R(a + 4 * i) = w[i];
        while (R(0x4002200C) & 1) ;
        ok &= !(R(0x4002200C) & 0x14) && R(a + 4 * i) == w[i];
    }
    R(0x40022010) = 0x80;                               /* locked again */
    return ok;
}
/* The newest entry if it says "on trial", else 0 */
static const entry *on_trial(void)
{
    const entry *last = 0;
    for (const entry *e = (const entry *)REC_A; e < (const entry *)REC_END; e++)
        if (e->seq != 0xFFFFFFFFu && e->crc == crc12(e) && (!last || e->seq > last->seq)) last = e;
    return last && last->kind == START ? last : 0;
}
/* On trial: record "passed". In any other state, nothing. Never erases. */
static void passed(void)
{
    const entry *last = on_trial();
    if (!last) return;
    entry n = { last->seq + 1, PASSED, 0, 0, last->fw, 0 };
    n.crc = crc12(&n);
    u32 end = ((u32)last & ~(PAGE - 1)) + PAGE;
    for (u32 a = (u32)(last + 1); a < end; a += sizeof n)
        if (blank(a, end) && program(a, (const u32 *)&n)) return;
}

/* Every 100 ms, in place of the firmware's own tick, which it calls. */
void tick(void)
{
    if (!(R(0x40020058) & 1)) {                         /* serial receiving not set up yet: just started */
        S->ticks = 0; S->replied = S->answered = S->done = 0;
    }
    ui_tick();
    if (S->ticks < 0xFFFFFFFFu) S->ticks++;
    if (S->ticks >= 600 && S->answered && !S->done) { S->done = 1; passed(); }
}

static int updater_there(void)
{
    u32 start = R(0x08000004);
    return start - 0x08018000u < 0x2000u && R(0x08018000) != 0xFFFFFFFFu;
}
static int idle(void)
{
    if (S->ticks < 60) return 0;                        /* heater readings and faults count from 5 s */
    if (B(RUN) || B(RUN + 1) || B(MENU) != 6 || B(CALST)) return 0;
#if LEARN
    if (B(HL5 + 32) || B(HL5 + 41)) return 0;           /* a run about to start, or the choice screen */
#endif
    for (int i = 0; i < 2; i++) {
        int t = ((volatile int16_t *)HEAT_T)[i];        /* 0.1 C; -32768 = sensor fault */
        if (t <= -400 || t >= 500) return 0;
    }
    return 1;
}
/* A command line from the serial port. Ours are matched whole, checksum included. */
void command(u32 len)
{
    static const char U1[] = "!LU1*28", U0[] = "!LU0*29", V0[] = "!LV0*2A";
    volatile u8 *line = (volatile u8 *)LINE;
    int u1 = len == 7, u0 = u1, v0 = u1;
    for (int i = 0; i < 7; i++) { u1 &= line[i] == U1[i]; u0 &= line[i] == U0[i]; v0 &= line[i] == V0[i]; }
    S->replied = 0;
    if (!u1 && !u0 && !v0) cmd_line(len);
    else {
        line[4] = 0;                                    /* the reply repeats the command from here */
        if (v0) {                                       /* the line ends in its own \r\n */
            print("\r\nFPV %s", (const char *)VERSION);
            reply(OK, 0);
        } else if (u0) reply(OK, !updater_there() ? 0 : on_trial() ? 2 : 1);
        else if (!updater_there()) reply(FAIL, 0);
        else if (!idle()) reply(BUSY, 0);
        else {
            reply(OK, 1);
            for (u32 i = 0; i < 1000000 && !(R(0x40013800) & 0x40); i++) ;    /* until it's all sent */
            __asm volatile("cpsid i");
            MAIL[0] = 0x55504446u; MAIL[1] = ~0x55504446u;
            __asm volatile("dsb");
            R(0xE000ED0C) = 0x05FA0004u;
            __asm volatile("dsb");
            for (;;) ;
        }
    }
    if (S->replied) S->answered = 1;
}
/* In place of the first two instructions of the firmware's reply routine: notes that it ran. */
__attribute__((naked)) void reply_seen(void)
{
    __asm volatile(
        "movw r2, #0x2044\n movt r2, #0x2000\n movs r3, #1\n strb r3, [r2]\n"
        "push {r4, lr}\n mov r3, r1\n"
        "movw r2, %0\n movt r2, %1\n bx r2\n" :: "i"(((REPLY + 4) & 0xFFFF) | 1), "i"((REPLY + 4) >> 16));
}
_Static_assert(__builtin_offsetof(state, replied) == 4, "reply_seen writes S->replied");
