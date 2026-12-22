/* X4L: Dry Harder - MIT license (see LICENSE)
 * Serial updater for the dryer (GD32F303CB). Lives at 0x08018000 (8 KB), never updated over serial.
 * Formats and rules: update-format.md. Reasons: ../docs/wireless-updates.md.
 *
 * - Uses nothing outside its own 8 KB: the code elsewhere may be half replaced.
 * - No interrupts. Everything is polled, at 8 MHz.
 * - Never drives a heater: PA9/PA10 are set low first and stay low.
 * - Every flash erase and write goes through writable(), which refuses the first page, the updater
 *   itself and the dryer's saved data.
 * - No initialised or zeroed variables: the build refuses .data and .bss. State is in *S, set in session().
 */
#include <stdint.h>
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32;

#define UPDATER_VERSION 1
#define R(a) (*(volatile u32 *)(a))

/* ---- memory ---- */
#define FLASH      0x08000000u
#define PAGE       0x800u
#define MAIN       0x08000800u          /* main firmware, after the first page */
#define MAIN_END   0x0800C000u
#define HOLD       0x0800C000u          /* holding area */
#define HOLD_HDR   0x08017800u          /* its last page: the file header */
#define HOLD_END   0x08018000u
#define REC_A      0x0801D800u          /* update record, two pages */
#define REC_B      0x0801E000u
#define REC_END    0x0801E800u
#define MAX_LEN    (MAIN_END - MAIN)
#define FACTORY_START 0x08000241u
#define CHIP_ID    0x1FFFF7E8u
#define MAIL       ((volatile u32 *)0x20002000u)
#define MAIL_UPDATE 0x55504446u         /* the main firmware asks for an update */
#define MAIL_GO     0x4F474F47u         /* this updater to itself: skip the wait, start the firmware */

/* ---- chip registers ---- */
#define RCU_CTL0   R(0x40021000u)
#define RCU_CFG0   R(0x40021004u)
#define RCU_APB2EN R(0x40021018u)
#define PCF0       R(0x40010004u)
#define GPA_CTL0   R(0x40010800u)
#define GPA_CTL1   R(0x40010804u)
#define GPA_ISTAT  R(0x40010808u)
#define GPA_BC     R(0x40010814u)
#define GPB_CTL0   R(0x40010C00u)
#define GPB_BOP    R(0x40010C10u)
#define U_STAT     R(0x40013800u)
#define U_DATA     R(0x40013804u)
#define U_BAUD     R(0x40013808u)
#define U_CTL0     R(0x4001380Cu)
#define FMC_KEY    R(0x40022004u)
#define FMC_STAT   R(0x4002200Cu)
#define FMC_CTL    R(0x40022010u)
#define FMC_ADDR   R(0x40022014u)
#define WDG_CTL    R(0x40003000u)
#define WDG_PSC    R(0x40003004u)
#define WDG_RLD    R(0x40003008u)
#define WDG_STAT   R(0x4000300Cu)
#define ST_CTL     R(0xE000E010u)
#define ST_LOAD    R(0xE000E014u)
#define ST_VAL     R(0xE000E018u)
#define VTOR       R(0xE000ED08u)
#define AIRCR      R(0xE000ED0Cu)

/* ---- formats ---- */
typedef struct {
    u8 magic[4]; u16 ver, hlen; u8 board[12]; u32 len, crc, page0; u8 text[24];
    u8 recver, relearn; u16 zero; u32 hcrc;
} header;
typedef struct { u32 seq; u8 kind, count; u16 zero; u32 fw, crc; } entry;
_Static_assert(sizeof(header) == 64 && sizeof(entry) == 16, "layout");
#define SLOTS (PAGE / sizeof(entry))

enum { PENDING = 1, TRIAL = 2, START = 3, PASSED = 4 };
enum { WHY_ASKED = 1, WHY_SET = 2, WHY_FAILED = 3, WHY_BROKEN = 4 };
enum { E_ORDER = 1, E_HEADER, E_BOARD, E_LENGTH, E_PAGE0, E_OFFSET, E_FLASH, E_CRC, E_TYPE };
#define MAX_PAYLOAD 260u
#define MAX_STARTS 3

typedef struct {
    u32 ms;                 /* counted from SysTick; stops while flash is being written */
    u32 last_msg, last_byte;
    u32 n;                  /* bytes in rx */
    u32 next;               /* next offset wanted */
    u8 why, open, done, heard;
    u32 out_crc;
    header h;
    u8 rx[6 + MAX_PAYLOAD + 4 + 2];
} state;
#define S ((state *)0x20002010u)

void entry_point(void);
static void __attribute__((noreturn)) restart(void);
extern u32 vectors[];

/* ================= small things ================= */
static u32 crc_add(u32 c, u8 b)
{
    c ^= (u32)b << 24;
    for (int i = 0; i < 8; i++) c = (c & 0x80000000u) ? (c << 1) ^ 0x04C11DB7u : c << 1;
    return c;
}
static void feed(void) { WDG_CTL = 0xAAAA; }

static u32 __attribute__((noinline)) crc_of(const void *p, u32 n)
{
    const u8 *b = p; u32 c = 0xFFFFFFFFu;
    while (n--) { c = crc_add(c, *b++); if (!(n & 0xFFF)) feed(); }
    return c;
}
/* the first page as the factory has it: this dryer's own start address points at the updater */
static u32 page0_crc(void)
{
    const u8 *b = (const u8 *)FLASH; u32 c = 0xFFFFFFFFu;
    for (u32 i = 0; i < PAGE; i++)
        c = crc_add(c, (i - 4 < 4) ? (u8)(FACTORY_START >> (8 * (i - 4))) : b[i]);
    return c;
}
static int __attribute__((noinline)) same(const void *a, const void *b, u32 n)
{
    const u8 *x = a, *y = b;
    while (n--) if (*x++ != *y++) return 0;
    return 1;
}
static void __attribute__((noinline)) copy(void *to, const void *from, u32 n)
{
    volatile u8 *x = to; const u8 *y = from;
    while (n--) *x++ = *y++;
}
static u32 get32(const u8 *p) { return p[0] | p[1] << 8 | p[2] << 16 | (u32)p[3] << 24; }
static void put32(u8 *p, u32 v) { p[0] = v; p[1] = v >> 8; p[2] = v >> 16; p[3] = v >> 24; }

static void clock_start(void) { ST_LOAD = 8000 - 1; ST_VAL = 0; ST_CTL = 5; S->ms = 0; }   /* 1 ms at 8 MHz */
static void tick(void) { if (ST_CTL & (1u << 16)) { S->ms++; feed(); } }

/* ================= flash ================= */
static int writable(u32 a)
{
    return (a >= MAIN && a < HOLD_END) || (a >= REC_A && a < REC_END);
}
static int flash_wait(void)
{
    while (FMC_STAT & 1) ;
    u32 st = FMC_STAT;
    FMC_STAT = 0x34;                                    /* clear end, write-protect and program errors */
    return !(st & 0x14);
}
static void flash_unlock(void)
{
    if (FMC_CTL & 0x80) { FMC_KEY = 0x45670123u; FMC_KEY = 0xCDEF89ABu; }
}
static int __attribute__((noinline)) blank(u32 a, u32 n)
{
    for (; n; n -= 4, a += 4) if (R(a) != 0xFFFFFFFFu) return 0;
    return 1;
}
static int __attribute__((noinline)) erase(u32 a)
{
    if (!writable(a) || (a & (PAGE - 1))) return 0;
    feed(); flash_unlock(); flash_wait();
    FMC_CTL = 2; FMC_ADDR = a; FMC_CTL = 0x42;
    int ok = flash_wait();
    FMC_CTL = 0x80;
    feed();
    return ok && blank(a, PAGE);
}
/* n is a multiple of 4; from may be anywhere in RAM or flash */
static int __attribute__((noinline)) program(u32 a, const void *from, u32 n)
{
    const u8 *p = from; int ok = 1;
    if (!n || (n & 3) || (a & 3) || !writable(a) || !writable(a + n - 1)) return 0;
    feed(); flash_unlock(); flash_wait();
    FMC_CTL = 1;
    for (u32 i = 0; ok && i < n; i += 4) { R(a + i) = get32(p + i); ok = flash_wait(); }
    FMC_CTL = 0x80;
    return ok && same((const void *)a, from, n);
}

/* ================= update record ================= */
static const entry *newest(void)
{
    const entry *best = 0;
    for (const entry *e = (const entry *)REC_A; e < (const entry *)REC_END; e++)
        if (e->seq != 0xFFFFFFFFu && e->crc == crc_of(e, 12) && (!best || e->seq > best->seq)) best = e;
    return best;
}
/* Adds an entry with at least `room` blank slots after it on its page. The newest entry's page is
 * never erased, so a power cut can lose this entry but not the one before. */
static int __attribute__((noinline)) record(u8 kind, u8 count, u32 fw, u32 room)
{
    entry e; const entry *last = newest();
    e.seq = last ? last->seq + 1 : 1; e.kind = kind; e.count = count; e.zero = 0; e.fw = fw;
    e.crc = crc_of(&e, 12);
    if (last) {
        u32 a = (u32)(last + 1), end = ((u32)last & ~(PAGE - 1)) + PAGE;
        for (; a + (room + 1) * sizeof e <= end; a += sizeof e)
            if (blank(a, end - a) && program(a, &e, sizeof e)) return 1;
    }
    u32 page = last && (u32)last < REC_B ? REC_B : REC_A;
    for (int i = 0; i < 3; i++)
        if (erase(page) && program(page, &e, sizeof e)) return 1;
    return 0;
}

/* ================= the update file ================= */
static u32 header_problem(const header *h)
{
    if (get32(h->magic) != 0x50555046u || h->ver != 1 || h->hlen != 64 || h->hcrc != crc_of(h, 60)
        || h->text[23] || !h->len || (h->len & 3)) return E_HEADER;
    if (!same(h->board, (const void *)CHIP_ID, 12)) return E_BOARD;
    if (h->len > MAX_LEN) return E_LENGTH;
    if (h->page0 != page0_crc()) return E_PAGE0;
    return 0;
}
/* Copies the holding area over the main firmware and blanks the rest of its space. */
static int install(u32 fw)
{
    const header *h = (const header *)HOLD_HDR;
    if (header_problem(h) || h->crc != fw || crc_of((const void *)HOLD, h->len) != fw) return 0;
    /* A record cut short while being written can read as good now and bad later. Write it again,
     * whole, before touching the main firmware. */
    if (!record(PENDING, 0, fw, 0)) return 0;
    for (int tries = 0; tries < 3; tries++) {
        int ok = 1;
        for (u32 off = 0; ok && off < MAX_LEN; off += PAGE) {
            u32 n = off < h->len ? h->len - off : 0;
            if (n > PAGE) n = PAGE;
            ok = erase(MAIN + off) && (!n || program(MAIN + off, (const void *)(HOLD + off), n));
        }
        if (ok && crc_of((const void *)MAIN, h->len) == fw && record(TRIAL, 0, fw, 0)) return 1;
    }
    return 0;
}

/* ================= serial ================= */
static void serial_start(void)
{
    RCU_CTL0 |= 1u << 16;                               /* 8 MHz crystal; if it doesn't start, the   */
    for (u32 i = 0; i < 200000 && !(RCU_CTL0 & (1u << 17)); i++) ;     /* chip's own 8 MHz clock (1 %) */
    if (RCU_CTL0 & (1u << 17)) {
        RCU_CFG0 = (RCU_CFG0 & ~3u) | 1;
        while ((RCU_CFG0 & 0xC) != 4) ;
    }
    RCU_APB2EN |= 1u | 1u << 3 | 1u << 14;              /* AFIO, port B, USART0 */
    (void)RCU_APB2EN;
    PCF0 |= 4;                                          /* USART0 on PB6 / PB7 */
    U_BAUD = 69;                                        /* 8 MHz / 69 = 115942, 0.6 % off 115200 */
    U_CTL0 = 0x200C;
    GPB_BOP = 1u << 6 | 1u << 7;
    GPB_CTL0 = (GPB_CTL0 & 0x00FFFFFFu) | 0x8B000000u;  /* PB7 input with pull-up, PB6 serial out */
}
static void send(u8 b) { while (!(U_STAT & 0x80)) tick(); U_DATA = b; }
static void send_crc(u8 b) { S->out_crc = crc_add(S->out_crc, b); send(b); }
static void answer(u8 type, u8 num, const u8 *p, u32 n)
{
    S->out_crc = 0xFFFFFFFFu;
    send(0xA5); send(0x5A);
    send_crc(type); send_crc(num); send_crc(n); send_crc(0);
    while (n--) send_crc(*p++);
    u32 c = S->out_crc;
    for (int i = 0; i < 4; i++, c >>= 8) send(c);
}
static void sent(void) { while (!(U_STAT & 0x40)) tick(); }

static void ack(u8 num, u32 v) { u8 p[4]; put32(p, v); answer(0x82, num, p, 4); }
static void nak(u8 num, u8 reason)
{
    u8 p[8]; put32(p, reason); put32(p + 4, S->next); answer(0x83, num, p, 8);
}
static void info(u8 num)
{
    u8 p[24]; const entry *e = newest();
    p[0] = 1; p[1] = UPDATER_VERSION; p[2] = S->why; p[3] = 0;
    if (e && (e->kind == TRIAL || e->kind == START)) p[3] = e->count >= MAX_STARTS ? 3 : 1;
    if (e && e->kind == PASSED) p[3] = 2;
    copy(p + 4, (const void *)CHIP_ID, 12); put32(p + 16, page0_crc()); put32(p + 20, S->next);
    answer(0x81, num, p, 24);
}

/* ================= messages ================= */
static void begin(u8 num, const u8 *p, u32 n)
{
    S->open = S->done = 0; S->next = 0;
    if (n != 64) { nak(num, E_HEADER); return; }
    copy(&S->h, p, 64);
    u32 bad = header_problem(&S->h);
    if (!bad && !erase(HOLD_HDR)) bad = E_FLASH;        /* whatever was held before no longer counts */
    if (bad) { nak(num, bad); return; }
    S->open = 1; ack(num, 0);
}
static void data(u8 num, const u8 *p, u32 n)
{
    if (!S->open) { nak(num, E_ORDER); return; }
    u32 off = n >= 4 ? get32(p) : 0xFFFFFFFFu, len = S->h.len;
    if (off >= len || (off & 255)) { nak(num, E_OFFSET); return; }
    u32 want = len - off < 256 ? len - off : 256;
    p += 4; n -= 4;
    if (n != want || off > S->next) { nak(num, E_OFFSET); return; }
    if (off < S->next) {                                /* a repeat */
        if (same((const void *)(HOLD + off), p, n)) ack(num, off + n); else nak(num, E_OFFSET);
        return;
    }
    if ((!(off & (PAGE - 1)) && !erase(HOLD + off)) || !program(HOLD + off, p, n)) {
        S->next = off & ~(PAGE - 1);                    /* that page has to be sent again */
        nak(num, E_FLASH); return;
    }
    S->next = off + n; ack(num, S->next);
}
static void finish(u8 num)
{
    if (!S->open || S->next != S->h.len) { nak(num, E_ORDER); return; }
    if (!S->done) {
        u32 bad = 0;
        if (crc_of((const void *)HOLD, S->h.len) != S->h.crc) bad = E_CRC;
        else if (!program(HOLD_HDR, &S->h, 64)) bad = E_FLASH;
        if (bad) { S->open = 0; S->next = 0; nak(num, bad); return; }
        S->done = 1;
    }
    ack(num, S->h.len);
}
static void message(u8 type, u8 num, const u8 *p, u32 n)
{
    if (type == 1) info(num);
    else if (type == 2) begin(num, p, n);
    else if (type == 3) data(num, p, n);
    else if (type == 4) finish(num);
    else if (type == 5) {
        if (!S->done) { nak(num, E_ORDER); return; }
        if (n != 4 || get32(p) != S->h.crc) { nak(num, E_CRC); return; }
        if (!record(PENDING, 0, S->h.crc, 0)) { nak(num, E_FLASH); return; }
        ack(num, S->h.len); sent();
        restart();                                      /* the install itself is always done at start-up */
    }
    else if (type == 6) {
        if (S->why == WHY_BROKEN) { nak(num, E_ORDER); return; }
        ack(num, 0); sent();
        MAIL[1] = ~MAIL_GO; MAIL[0] = MAIL_GO; restart();
    }
    else nak(num, E_TYPE);
}
/* Drop the first byte, and everything up to the next possible start. */
static void skip(void)
{
    u32 i = 1;
    while (i < S->n && S->rx[i] != 0xA5) i++;
    S->n -= i; copy(S->rx, S->rx + i, S->n);
}
static void parse(void)
{
    u8 *b = S->rx;
    while (S->n) {
        if (b[0] != 0xA5 || (S->n >= 2 && b[1] != 0x5A)) { skip(); continue; }
        if (S->n < 6) return;
        u32 len = b[4] | b[5] << 8;
        if (len > MAX_PAYLOAD) { skip(); continue; }
        if (S->n < 10 + len) return;
        if (get32(b + 6 + len) != crc_of(b + 2, 4 + len)) { skip(); continue; }
        S->n = 0; S->heard = 1;
        message(b[2], b[3], b + 6, len);
        S->last_msg = S->ms;
        return;
    }
}
/* Waits for the ESP32. Leaves only by restarting. */
static void __attribute__((noreturn)) session(u8 why)
{
    S->n = 0; S->next = 0; S->open = S->done = S->heard = 0; S->why = why;
    serial_start(); clock_start();
    S->last_msg = S->last_byte = 0;
    for (;;) {
        tick();
        u32 st = U_STAT;
        if (st & 0x28) {                                /* a byte, or one was lost */
            u8 b = U_DATA;
            if (st & 0x20) { S->rx[S->n++] = b; S->last_byte = S->ms; parse(); }
        } else if (S->n && S->ms - S->last_byte > 50) {
            skip(); parse();                            /* a message that stopped half way */
        }
        if (why != WHY_BROKEN && S->ms - S->last_msg > (why == WHY_FAILED && !S->heard ? 60000u : 30000u)) {
            MAIL[1] = ~MAIL_GO; MAIL[0] = MAIL_GO; restart();
        }
    }
}

/* ================= start-up ================= */
static void __attribute__((noreturn)) restart(void)
{
    __asm volatile("dsb");
    AIRCR = 0x05FA0004u;
    __asm volatile("dsb");
    for (;;) ;
}
static void __attribute__((noreturn)) start_firmware(int watchdog)
{
    ST_CTL = 0; ST_LOAD = 0; ST_VAL = 0;
    if (watchdog) {                                     /* 8 s; the firmware then sets its own 3 s */
        WDG_CTL = 0xCCCC; WDG_CTL = 0x5555;
        WDG_PSC = 6; WDG_RLD = 1249;
        for (u32 i = 0; i < 100000 && (WDG_STAT & 3); i++) ;
        WDG_CTL = 0xAAAA;
    }
    VTOR = 0;
    __asm volatile("dsb\n isb\n msr msp, %0\n bx %1" :: "r"(R(FLASH)), "r"(FACTORY_START));
    __builtin_unreachable();
}
/* SET (PA5, high = touched) held for a full second from the start */
static int set_held(void)
{
    int held = 1;
    GPA_BC = 1u << 5;
    GPA_CTL0 = (GPA_CTL0 & ~0x00F00000u) | 0x00800000u; /* input with pull-down */
    clock_start();
    while (held && S->ms < 1000) { tick(); if (S->ms > 1 && !(GPA_ISTAT & (1u << 5))) held = 0; }
    GPA_CTL0 = (GPA_CTL0 & ~0x00F00000u) | 0x00400000u; /* as after a restart */
    return held;
}
void __attribute__((noreturn)) entry_point(void)
{
    RCU_APB2EN |= 1u << 2;                              /* port A: both heaters off, before anything else */
    (void)RCU_APB2EN;
    GPA_BC = 1u << 9 | 1u << 10;
    GPA_CTL1 = (GPA_CTL1 & ~0xFF0u) | 0x220u;
    VTOR = (u32)vectors;
    feed();

    u32 m0 = MAIL[0], m1 = MAIL[1];
    MAIL[0] = MAIL[1] = 0;
    int asked = m0 == MAIL_UPDATE && m1 == ~MAIL_UPDATE, go = m0 == MAIL_GO && m1 == ~MAIL_GO;

    const entry *e = newest();
    if (e && e->kind == PENDING) {
        if (install(e->fw)) restart();
        session(WHY_BROKEN);
    }
    if (asked) session(WHY_ASKED);
    if (!go && set_held()) session(WHY_SET);
    if (e && (e->kind == TRIAL || e->kind == START)) {
        if (e->count >= MAX_STARTS) { if (!go) session(WHY_FAILED); }
        /* a start that can't be counted would never lead to a rescue: offer it now */
        else if (!record(START, e->count + 1, e->fw, 4) && !go) session(WHY_FAILED);
        start_firmware(1);
    }
    start_firmware(0);
}
static void __attribute__((noreturn)) fault(void) { restart(); }

__attribute__((section(".vectors"), used)) u32 vectors[16] = {
    0x20000FB8u, (u32)entry_point, (u32)fault, (u32)fault, (u32)fault, (u32)fault, (u32)fault, 0,
    0, 0, 0, (u32)fault, (u32)fault, 0, (u32)fault, (u32)fault };
