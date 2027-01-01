// Memory-only register replay for the opt-in LABM0002 descriptor receiver.
// No Windows APIs, firmware, block backends, devices or host physical memory.
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include "Msdc.h"

#ifndef A05_DMA_REPLAY
#error Only build with the isolated test runner
#endif

enum FAULT {
    OK, Missing, NoWindow, Unaligned, AlreadyHeld, AfterRam, OtherTag, NoToken,
    High, Address, Control, Pending, BusyBus, IrqEarly, AutoLost, R1, AutoR1,
    Crc, EarlyData, NoClock, LateSample, Backwards, Deadline, LateError,
    LostDone, FifoDirty, MissingOwner, BadDescriptor, LeftGuard, RightGuard,
    StaleFirst, ShortLast, Timeout, Stuck, LostTag, LostCfg, RestoreFault,
    LeftOver, Last
};

typedef struct {
    unsigned cfg, control, status, base, lba, count, irq;
    unsigned commands, starts, stops, released, diagnostic, times, reads, writes;
    unsigned index;
    enum FAULT fault;
} HOST;

static HOST h;
static A05_CARD card;
static A05_DMA_ARENA arena;
_Alignas(4096) static A05_U32 memory[A05_DMA_WINDOW / 4];
static A05_U8 data[A05_MAX_BYTES + 2];
static unsigned long long checks;
static unsigned ok, failures, cuts;

#define TEST(x) do { ++checks; if (!(x)) { \
    fprintf(stderr, "line %d, fault %u, sectors %u, step %u\n", __LINE__, \
            (unsigned)h.fault, h.count, h.index); exit(2); } } while (0)

A05_DMA_ARENA *A05DmaArena(void *ctx)
{
    TEST(ctx == &h);
    return h.fault == Missing ? NULL : &arena;
}

static A05_U32 value(unsigned word)
{
    return (word * 0x4162ba07U + 0x7351992dU) ^ h.lba;
}

static void validate(unsigned i, unsigned flags, unsigned next, unsigned dataAt, unsigned n)
{
    const A05_U32 *p = memory + i;
    const unsigned char *b = (const unsigned char *)p;
    unsigned sum = 0;
    for (unsigned j = 0; j < 16; ++j) sum += b[j];
    TEST((sum & 255) == 255 && (p[0] & ~0xff00U) == flags);
    TEST(p[1] == next && p[2] == dataAt && p[3] == n);
}

static void deliver(void)
{
    unsigned bytes = 512 * h.count;
    unsigned length = bytes / 4;
    unsigned first = bytes > 32768 ? 32768 : bytes;
    A05_U32 *dst = memory + 2048;
    TEST(h.cfg == 0x02200193 && h.control == 0x6100 && h.status == 2 && arena.held);
    TEST(h.base == arena.bus && h.commands == h.starts + 1);
    TEST(h.irq == (h.count == 1 ? 0x100 : 0x108));
    validate(0, 3, h.base + 28, h.base + 64, 0);
    for (unsigned i = 4; i < 16; ++i) TEST(memory[i] == 0);
    validate(16, bytes == first, bytes == first ? 0 : h.base + 80, h.base + 8192, first);
    if (bytes > first) validate(20, 1, 0, h.base + 40960, bytes - first);
    else for (unsigned i = 20; i < 24; ++i) TEST(memory[i] == 0);
    h.starts++;
    h.status |= 1;
    if (h.fault == Crc) { h.irq |= 1U << 15; return; }
    if (h.fault == Timeout) return;
    if (h.fault == LostDone) { h.irq = 0x3040U; return; }
    for (unsigned i = 0; i < length; ++i) {
        if ((h.fault == ShortLast && i >= length-2) || (h.fault == StaleFirst && i < 2)) continue;
        dst[i] = value(i);
    }
    if (h.fault != MissingOwner) memory[0] &= ~1U;
    if (h.fault == BadDescriptor) memory[h.index / 32] ^= 1U << (h.index % 32);
    if (h.fault == LeftGuard) (dst-32)[h.index] ^= 1;
    if (h.fault == RightGuard) dst[length+h.index] ^= 1;
    h.irq |= 0x3040U;
}

static A05_U32 readHost(void *ctx, A05_U32 reg)
{
    TEST(ctx == &h);
    h.reads++;
    switch (reg) {
    case 0xf8: return h.fault == OtherTag || (h.fault == LostTag && h.starts) ? 0x41305743 : A05_LAB_TAG;
    case 0xd0: return h.fault == NoToken ? 0 : 0x434f5731;
    case 0x00:
        if (h.fault == LostCfg && h.commands) return 0;
        if (h.fault == RestoreFault && h.released) return 0;
        return h.cfg;
    case 0x08: return 1U << 16;
    case 0x0c:
        if (h.fault == Pending) return 1;
        if (h.fault == IrqEarly && !h.commands && h.base) return 1;
        if (h.fault == LateError && h.stops) return h.irq | 0x8000;
        return h.irq;
    case 0x10: return 0;
    case 0x14: return h.fault == FifoDirty && h.stops ? 4 : 0;
    case 0x30: return 2U << 16;
    case 0x3c: return h.fault == BusyBus ? 1 : 0;
    case 0x40: return h.fault == R1 ? 0x80000900U : 0x900;
    case 0x80: return h.fault == AutoR1 ? 0x800 : 0x900;
    case 0x8c: return h.fault == High;
    case 0x90: return h.fault == Address && h.base ? h.base + 1 : h.base;
    case 0x98: return h.fault == Control && h.control ? 1 : h.control;
    case 0x9c: return h.status;
    default: TEST(0); return 0;
    }
}

static void writeHost(void *ctx, A05_U32 reg, A05_U32 v)
{
    TEST(ctx == &h);
    h.writes++;
    switch (reg) {
    case 0xd8:
        TEST((v >> 24) == 0xd1 + h.diagnostic);
        ++h.diagnostic;
        break;
    case 0x00:
        TEST(v == 0x02200193U || v == 0x0220019bU);
        h.cfg = v;
        if (v & 8U) ++h.released;
        break;
    case 0x98:
        if (v == 0x6101) deliver();
        else if (v == 0x6102) {
            TEST(h.starts == h.stops+1 && arena.held);
            ++h.stops;
            if (h.fault != Stuck) h.status = 2;
        } else {
            TEST(v == 0x6100 || v == 0);
            h.control = v;
        }
        break;
    case 0x9c: TEST(v == 2 || v == 0); h.status = v; break;
    case 0x90: TEST(!v || v == arena.bus); h.base = v; break;
    case 0x50: h.count = v; break;
    case 0x38: h.lba = v; break;
    case 0x34:
        TEST(h.count >= 1 && h.count <= 128 && h.lba <= A05_SECTORS - h.count);
        TEST(v == (h.count == 1 ? 0x02000891U : 0x22001092U));
        TEST(h.irq == 0 && !arena.held && h.commands == h.released);
        h.irq = h.count == 1 || h.fault == AutoLost ? 0x100 : 0x108;
        if (h.fault == EarlyData) h.irq |= 0x1000;
        ++h.commands;
        break;
    case 0x0c:
        TEST(h.irq == v && v == (h.count == 1 ? 0x3140 : 0x3148));
        h.irq = h.fault == LeftOver ? 0x8 : 0;
        break;
    default: TEST(0);
    }
}

static int now(void *ctx, A05_U64 *v)
{
    TEST(ctx == &h);
    ++h.times;
    if (h.fault == NoClock || (h.fault == LateSample && h.starts)) return 0;
    *v = 30000000 + h.times;
    if (h.fault == Backwards && h.starts) *v -= 80;
    if (h.fault == Deadline && h.starts) *v += 13000000;
    return 1;
}

static void init(enum FAULT fault, unsigned bus, unsigned at)
{
    memset(&card, 0, sizeof(card));
    memset(&h, 0, sizeof(h));
    memset(memory, 0x4a, sizeof(memory));
    h.index = at;
    h.cfg = 0x0220019b;
    h.fault = fault;
    arena.memory = fault == NoWindow ? NULL : memory;
    arena.held = fault == AlreadyHeld;
    arena.bus = fault == Unaligned ? bus+8 : fault == AfterRam ? 0xfffff000U : bus;
    card.context = &h;
    card.read = readHost;
    card.write = writeHost;
    card.time = now;
    card.frequency = 13000000;
    card.ready = 1;
}

static void test(unsigned n, unsigned lba)
{
    A05_U8 cdb[10] = {0x28,0,lba >> 24,lba >> 16,lba >> 8,lba,0,0,n,0};
    memset(data, 0xe4, sizeof(data));
    A05_RESULT r = A05Scsi(&card, cdb, sizeof(cdb), 1, data+1, 512*n);
    if (h.fault == OK) {
        ++ok;
        TEST(!r.key && !r.asc && r.bytes == n * 512U && card.ready && !card.fault);
        TEST(h.lba == lba && h.count == n && !h.irq && !h.base && !h.control &&
             !h.status && h.commands == h.starts && h.starts == h.stops &&
             h.released == h.commands && h.cfg == 0x0220019b && !arena.held);
        for (unsigned i = 0; i < r.bytes; i++)
            TEST(data[i+1] == (unsigned char)(value(i/4) >> (8 * (i%4))));
        TEST(data[0] == 0xe4 && data[r.bytes+1] == 0xe4);
        return;
    }
    ++failures;
    TEST(!r.bytes && r.key == 3 && r.asc == 0x11 && card.fault && !card.ready);
    for (unsigned i = 0; i < sizeof(data); ++i) TEST(data[i] == 0xe4);
    TEST(h.diagnostic == (card.fault == A05_TIMER ? 3U : 0U));
    TEST(arena.held == (h.fault == AlreadyHeld || h.fault == Stuck || h.fault == LostTag));
    if (h.fault == LostTag) TEST(!h.stops && h.starts == 1);
    else TEST(h.starts == h.stops);
    HOST before = h;
    TEST(A05Read(&card, lba, n, data, 512*n) == A05_NOT_READY);
    TEST(A05WriteOverlay(&card, 601088, n, data, 512*n) == A05_NOT_READY);
    TEST(A05Flush(&card) == A05_NOT_READY && A05Open(&card) == card.fault);
    TEST(!memcmp(&before, &h, sizeof(h)));
}

int main(void)
{
    unsigned bases[] = {A05_DMA_LOW, 0xa0c3f000U, A05_DMA_LAST-A05_DMA_WINDOW+1};
    for (unsigned b = 0; b < sizeof(bases)/sizeof(bases[0]); ++b) {
        init(OK, bases[b], 0);
        for (unsigned n = 1; n <= 128; ++n) {
            test(n,0);
            test(129-n, A05_SECTORS-(129-n));
        }
    }
    init(OK, A05_DMA_LOW, 0);
    TEST(A05Read(&card, 0, 0, data, 0) == A05_ARGUMENT);
    TEST(A05Read(&card, 0, 129, data, 512*129) == A05_ARGUMENT);
    TEST(A05Read(&card, 1, 1, data, 513) == A05_ARGUMENT);
    TEST(A05Read(&card, A05_SECTORS-8, 9, data, 9*512) == A05_ARGUMENT);
    TEST(A05Read(&card, ~(A05_U64)0, 8, data, 4096) == A05_ARGUMENT);
    TEST(A05Read(&card, 0, 1, NULL, 512) == A05_ARGUMENT);
    TEST(!h.reads && !h.writes);
    for (enum FAULT f = Missing; f < Last; ++f) {
        unsigned end = f == BadDescriptor ? 96*8 : (f == LeftGuard || f == RightGuard) ? 32 : 1;
        for (unsigned i = 0; i < end; ++i) {
            init(f, 0x7f120000U, i);
            test(128, 601088);
            if (f == BadDescriptor) cuts++;
        }
    }
    printf("read-dma ok=%u faults=%u mutations=%u checks=%llu\n", ok, failures, cuts, checks);
    return 0;
}
