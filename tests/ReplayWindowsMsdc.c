// Memory-only replay of the miniport's transport and SCSI command decoder.
// Read 34 + 33 synthetic GPT sectors from stdin. Never open a disk.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "Msdc.h"
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
#ifdef A05_LAB_COW
#define PRODUCT "A05LAB  MSDC PIO COW"
#define WP 0
#else
#define PRODUCT "A05LAB  MSDC PIO RO"
#define WP 0x80
#endif

static unsigned checks;
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "line %d: %s\n", __LINE__, #x); \
        exit(1); } ++checks; } while (0)

typedef enum {
    Good, WrongTag, WrongMode, IrqsOn, Busy, DmaBusy, DatLow, Stale,
    BadCounter, Timeout, Frozen, EarlyData, NoCmd, BadR1, BadAuto, TooMuch,
    WrongWidth, DataCrc, LateCrc, Stuck, BadCsd, BadMbr, BadHeader, BadTable,
    ExtraAuto, WrongPartition, BadCapacity, ShortData, Total,
    NoOverlay, TxFull, TxRx, FlushError
} Fault;

typedef struct {
    Fault fault;
    unsigned arg, count, opcode, events, remaining, position, commands, writes, polls;
    unsigned programs, flushes;
    A05_U64 clock;
#ifdef A05_LAB_TIMING
    unsigned diagnostics, words[3];
#endif
} Host;

static A05_U8 fixture[67 * 512];
static Host host;
static A05_CARD card;
static A05_U8 output[A05_MAX_BYTES + 16];

static A05_U32 receive(Host *h)
{
    CHECK(h->remaining >= 4);
    unsigned pos = h->position;
    unsigned sector = h->arg + pos / 512;
    h->position += 4;
    h->remaining -= 4;
    if (!h->remaining) h->events |= h->fault == DataCrc ? 0x8000U : 0x1000U;
    if (h->opcode == 8) {
        switch (pos) {
        case 176: return h->fault == WrongPartition ? 0x49000000U : 0x48000000U;
        case 184: return 0x100U;
        case 192: return 8;
        case 196: return h->fault == BadCsd ? 0x56U : 0x57U;
        case 212: return A05_SECTORS - (h->fault == BadCapacity);
        default: return 0;
        }
    }
    if (sector >= 34 && sector < A05_SECTORS - 33)
        return (sector << 9) ^ (pos % 512) ^ 0xaabbccddU;
    unsigned index = sector < 34 ? sector : sector - (A05_SECTORS - 67);
    A05_U8 *p = fixture + index * 512 + pos % 512;
    unsigned val = p[0] + (p[1] << 8) + (p[2] << 16) + ((unsigned)p[3] << 24);
    if (h->fault == BadMbr && !sector && pos == 508) val ^= 0x10000U;
    if (!pos && ((h->fault == BadHeader && sector == A05_SECTORS - 1) ||
                 (h->fault == BadTable && sector == A05_SECTORS - 33))) val ^= 1;
    return val;
}

static A05_U32 readHost(void *ctx, A05_U32 reg)
{
    Host *h = ctx;
    switch (reg) {
    case 0xf8: return h->fault == WrongTag ? 0x41303556U : A05_LAB_TAG;
#ifdef A05_LAB_COW
    case 0xd0: return h->fault == NoOverlay ? 0 : 0x434f5731U;
#endif
    case 0x00: return h->fault == WrongMode ? 0x02200199U : 0x0220019bU;
    case 0x30: return 2U << 16;
    case 0x08: return h->fault == DatLow ? 0 : 1U << 16;
    case 0x10: return h->fault == IrqsOn;
    case 0x3c: return h->fault == Busy;
    case 0x9c: return h->fault == DmaBusy;
    case 0x0c:
        ++h->polls;
        if (h->fault == Stale) return 0x100;
        if (h->events && h->fault == LateCrc && !h->remaining && ++h->position > h->count * 512 + 1)
            return h->events | 0x8000;
        return h->events;
    case 0x14:
        if (h->remaining && h->opcode >= 24) {
            if (h->fault == TxFull) return 128U << 16;
            return h->fault == TxRx ? 4 : 0;
        }
        if (h->remaining) {
            if (h->fault == TooMuch) return 132;
            if (h->fault == WrongWidth) return 3;
            if (h->fault == ShortData && h->remaining <= 128) return 0;
            return h->remaining >= 128 ? 128 : h->remaining;
        }
        return 0;
    case 0x40: return h->fault == BadR1 ? 0x800U : 0x900U;
    case 0x80: return h->fault == BadAuto ? 0x980U : 0x900U;
    case 0x1c: return receive(h);
    default: CHECK(0); return ~0U;
    }
}

static void writeHost(void *ctx, A05_U32 reg, A05_U32 value)
{
    Host *h = ctx;
    ++h->writes;
    switch (reg) {
    case 0x0c:
        CHECK(value == h->events && !h->remaining);
        if (h->fault != Stuck) h->events = 0;
        break;
#ifdef A05_LAB_COW
#ifdef A05_LAB_TIMING
    case 0xd8:
        CHECK(!card.ready && card.fault == A05_TIMER && h->diagnostics < 3);
        CHECK((value >> 24) == 0xd1U + h->diagnostics);
        h->words[h->diagnostics++] = value;
        return;
#endif
    case 0x18:
        CHECK((h->opcode == 24 || h->opcode == 25) && h->remaining >= 4);
        for (unsigned k = 0; k < 4; ++k)
            CHECK(output[1 + h->position++] == (A05_U8)(value >> (8 * k)));
        h->remaining -= 4;
        if (!h->remaining) h->events |= h->fault == DataCrc ? 0x8000U : 0x1000U;
        break;
    case 0xd4:
        CHECK(!h->events && !h->remaining && value == 0x464c5331U);
        ++h->flushes;
        if (h->fault == FlushError) h->events |= 0x8000;
        break;
#endif
    case 0x50: h->count = value; break;
    case 0x38: h->arg = value; break;
    case 0x34:
        CHECK(!h->events && !h->remaining && h->count && h->count <= A05_MAX_SECTORS);
        CHECK(h->arg <= A05_SECTORS - h->count);
#ifdef A05_LAB_COW
        if (value & (1U << 13)) {
            CHECK(h->commands >= 6 && value == (h->count == 1 ? 0x02002898U : 0x22003099U));
            CHECK((h->arg >= 2048 && h->arg + h->count <= 534528) ||
                  (h->arg >= 567296 && h->arg + h->count <= 50898944));
            ++h->programs;
        } else
#endif
        {
            CHECK((!h->commands && !h->arg && h->count == 1 && value == 0x02000888U) ||
                  (h->commands && value == (h->count == 1 ? 0x02000891U : 0x22001092U)));
        }
        ++h->commands;
        h->opcode = value & 63;
        h->position = 0;
        h->remaining = h->count * 512;
        h->events = 0x100U | ((h->count > 1 || h->fault == ExtraAuto) ? 8U : 0);
        if (h->fault == EarlyData) h->events = 0x1000U;
        if (h->fault == NoCmd || h->fault == Frozen) h->events = 0;
        break;
    default: CHECK(0);
    }
}

static int clockHost(void *ctx, A05_U64 *ticks)
{
    Host *h = ctx;
    if (h->fault == BadCounter) return 0;
    if (h->fault != Frozen) h->clock += h->fault == Timeout ? 100000 : 1;
    *ticks = h->clock;
    return 1;
}

static void reset(Fault fault)
{
    memset(&host, 0, sizeof(host));
    memset(&card, 0, sizeof(card));
    host.fault = fault;
    card.context = &host;
    card.read = readHost;
    card.write = writeHost;
    card.time = clockHost;
    card.frequency = 100000;
}

static void expectRead(A05_U8 op, unsigned length, unsigned count)
{
    A05_U8 cdb[16] = {0};
    unsigned bytes = count * 512;
    cdb[0] = op;
    cdb[length == 6 ? 3 : (length == 16 ? 9 : 5)] = 128;
    cdb[length == 6 ? 4 : (length == 10 ? 8 : (length == 12 ? 9 : 13))] = (A05_U8)count;
    memset(output, 0xe3, sizeof(output));
    A05_RESULT r = A05Scsi(&card, cdb, length, 1, output + 1, bytes);
    CHECK(r.bytes == bytes && !r.key && output[0] == 0xe3 && output[bytes + 1] == 0xe3);
    CHECK(host.opcode == (count == 1 ? 17U : 18U) && host.arg == 128 && host.count == count);
    for (unsigned i = 0; i < bytes; i += 4) {
        unsigned val = ((128U << 9) + i) ^ 0xaabbccddU;
        for (unsigned k = 0; k < 4; ++k) CHECK(output[i + k + 1] == (A05_U8)(val >> (8 * k)));
    }
}

static void testScsi(void)
{
    A05_U8 inq[6] = {0x12,0,0,0,96,0};
    A05_U8 cap10[10] = {0x25};
    A05_U8 cap16[16] = {0x9e,0x10};
    A05_U8 mode[10] = {0x5a,0x08,0x3f,0,0,0,0,0,64,0};
    A05_U8 read[16] = {0x88};
    const A05_U8 widths[8] = {6,10,10,0,16,12,0,0};
    unsigned before = host.commands;
    A05_RESULT r = A05Scsi(&card, inq, 6, 1, output, 96);
    CHECK(!r.key && r.bytes == 36 && memcmp(output + 8, PRODUCT, sizeof(PRODUCT) - 1) == 0);
    inq[1] = 1; inq[2] = 0x83;
    r = A05Scsi(&card, inq, 6, 1, output, 96);
    CHECK(!r.key && r.bytes == 28 && output[7] == 20);
    inq[4] = 4;
    CHECK(A05Scsi(&card, inq, 6, 1, output, 96).bytes == 4);
    CHECK(A05Scsi(&card, inq, 6, 0, output, 96).key == 5);
    CHECK(A05Scsi(&card, inq, 6, 1, NULL, 96).key == 5);
    r = A05Scsi(&card, cap10, 10, 1, output, 8);
    CHECK(!r.key && r.bytes == 8 && output[6] == 2 && output[7] == 0);
    cap16[13] = 32;
    r = A05Scsi(&card, cap16, 16, 1, output + 16, 32);
    CHECK(!r.key && r.bytes == 32 && !memcmp(output, output + 20, 8));
    r = A05Scsi(&card, mode, 10, 1, output, 64);
    CHECK(!r.key && r.bytes == 28 && output[3] == WP && output[8] == 8);
    read[2] = 1; read[13] = 1;
    CHECK(A05Scsi(&card, read, 16, 1, output, 512).asc == 0x21);
    read[2] = 0;
    CHECK(A05Scsi(&card, read, 16, 1, output, 511).key == 5);
    CHECK(A05Scsi(&card, read, 16, 0, output, 512).key == 5);
    read[13] = 0;
    CHECK(!A05Scsi(&card, read, 16, 1, NULL, 0).key);
    for (unsigned op = 0; op <= 255; ++op) {
        A05_U8 c[16] = {0};
        c[0] = (A05_U8)op;
        unsigned width = widths[op >> 5];
        for (unsigned len = 0; len <= 17; ++len) {
            if (len != width || !len) CHECK(A05Scsi(&card, c, len, 1, output, 512).key);
        }
        memset(output, 0xa5, 512);
        r = A05Scsi(&card, c, width, 0, output, 512);
        if (op == 0x0a || op == 0x2a || op == 0x8a || op == 0xaa) {
            CHECK(r.key == (WP ? 7 : 5) && r.asc == (WP ? 0x27 : 0x24));
        }
        if (op == 0x42 || op == 0x04 || op == 0x93) CHECK(r.key == 7 && r.asc == 0x27);
        CHECK(r.bytes == 0);
        for (unsigned i = 0; i < 512; ++i) CHECK(output[i] == 0xa5);
    }
    CHECK(host.commands == before);
    expectRead(0x08, 6, 1);
    expectRead(0x28, 10, 8);
    expectRead(0xa8, 12, 32);
    expectRead(0x88, 16, 128);
}

#ifdef A05_LAB_COW
#include "ReplayWindowsCow.inc"
#endif

#ifdef A05_LAB_TIMING
#include "ReplayMsdcTimer.inc"
#endif

int main(int argc, char **argv)
{
#ifdef _WIN32
    CHECK(_setmode(_fileno(stdin), _O_BINARY) >= 0);
#endif
    CHECK(fread(fixture, 1, sizeof(fixture), stdin) == sizeof(fixture));
    reset(Good);
    if (argc == 2) {
        CHECK((int)A05Open(&card) == atoi(argv[1]));
        CHECK(card.fault && !card.ready);
        return 0;
    }
    CHECK(A05Read(&card, 0, 1, output, 512) == A05_NOT_READY);
    CHECK(A05Open(&card) == A05_OK && card.ready && host.commands == 6);
    CHECK(A05Open(&card) == A05_OK && host.commands == 6);
    CHECK(A05Read(&card, 0, 0, output, 0) == A05_ARGUMENT);
    CHECK(A05Read(&card, 0, 129, output, 129 * 512) == A05_ARGUMENT);
    CHECK(A05Read(&card, ~0ULL, 1, output, 512) == A05_ARGUMENT);
    CHECK(A05Read(&card, A05_SECTORS - 1, 2, output, 1024) == A05_ARGUMENT);
    CHECK(A05Read(&card, 0, 1, NULL, 512) == A05_ARGUMENT);
    CHECK(A05Read(&card, 0, 1, output, 513) == A05_ARGUMENT);
    CHECK(host.commands == 6 && !card.fault);
    CHECK(A05Read(&card, A05_SECTORS - 1, 1, output, 512) == A05_OK);
    CHECK(!memcmp(output, "EFI PART", 8));
    testScsi();
    for (Fault f = WrongTag; f < Total; f++) {
        reset(f);
        CHECK(A05Open(&card) != A05_OK && !card.ready && card.fault != A05_OK);
        unsigned prior = host.writes;
        CHECK(A05Open(&card) != A05_OK);
        CHECK(A05Read(&card, 128, 1, output, 512) == A05_NOT_READY);
        CHECK(host.writes == prior && host.polls < 140000);
        if (f <= BadCounter) CHECK(host.commands == 0);
    }
    for (Fault f = DataCrc; f <= Stuck; f++) {
        reset(Good);
        CHECK(A05Open(&card) == A05_OK);
        host.fault = f;
        memset(output, 0xd7, sizeof(output));
        CHECK(A05Read(&card, 128, 128, output, 65536) == A05_EVENT);
        for (unsigned i = 0; i < sizeof(output); ++i) CHECK(output[i] == 0xd7);
    }
#ifdef A05_LAB_COW
    testOverlay();
#ifdef A05_LAB_TIMING
    testTimer();
#endif
#endif
    printf("OK %s, %u checks, %u init faults, 256 SCSI opcodes\n", PRODUCT, checks, Total - 1);
    return 0;
}
