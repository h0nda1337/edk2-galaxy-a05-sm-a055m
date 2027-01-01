// Freestanding AArch64 test, QEMU virt only. Use run_windows_handoff.py.
// Treat the emulated controller as a device across two owners. No boot
// image, Windows libraries, semihosting, or hardware MMC base address.
#include "Msdc.h"
#include "../A05Pkg/Include/Library/A05PioRead.h"

__asm__(".text\n.global _start\n_start:\n"
        "ldr x0, =0x47000000\nmov sp, x0\nbl run\n1: wfi\nb 1b\n");

// GCC can emit this for the initialized local SCSI reply buffer.
void *memset(void *dest, int value, __SIZE_TYPE__ len)
{
    volatile A05_U8 *p = dest;
    while (len--) *p++ = (A05_U8)value;
    return dest;
}

static A05_CARD card;
static A05_U8 data[A05_MAX_BYTES];

static A05_U32 rd(void *ctx, A05_U32 off)
{
    (void)ctx;
    return *(volatile A05_U32 *)(unsigned long)(A05_LAB_BASE + off);
}

static void wr(void *ctx, A05_U32 off, A05_U32 value)
{
    (void)ctx;
    *(volatile A05_U32 *)(unsigned long)(A05_LAB_BASE + off) = value;
    __asm__ volatile("dsb sy" ::: "memory");
}

static int ticks(void *ctx, A05_U64 *now)
{
    (void)ctx;
    __asm__ volatile("isb\nmrs %0, cntvct_el0" : "=r" (*now));
    return 1;
}

// The pre-handoff owner only speaks the shared read protocol.
static int attached(A05_CARD *c)
{
#ifdef A05_LAB_COW
    return rd(c, A05_LAB_ID) == 0x41303557U;
#else
    return rd(c, A05_LAB_ID) == 0x41303556U;
#endif
}

static int idle(A05_CARD *c)
{
    return rd(c, Cfg) == FixedConfig && rd(c, Bus) == (2U << 16) &&
           !rd(c, Enables) && !rd(c, Busy) && !rd(c, DmaStatus) &&
           (rd(c, Pins) & (1U << 16)) && !rd(c, Fifo);
}

static A05_RESULT io(int write, A05_U32 lba, A05_U32 n)
{
    A05_U8 cdb[10] = {write ? 0x2a : 0x28, write ? 8 : 0,
                       lba >> 24, lba >> 16, lba >> 8, lba, 0, n >> 8, n, 0};
    return A05Scsi(&card, cdb, 10, !write, data, n * 512);
}

static int pattern(A05_U32 n, A05_U8 value)
{
    for (A05_U32 i = 0; i < n * 512; ++i)
        if (data[i] != value) return 0;
    return 1;
}

#define REQUIRE(x) do { if (!(x)) return __LINE__; } while (0)

#ifdef A05_TIMER_GUEST
#include "WindowsTimerGuest.inc"
#endif

static unsigned test(unsigned expected)
{
    card.read = rd;
    card.write = wr;
    card.time = ticks;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r" (card.frequency));
    REQUIRE(attached(&card) && idle(&card));
    // The Windows transport must refuse the UEFI endpoint without a command.
    REQUIRE(A05Open(&card) == A05_DEVICE && !card.ready && !rd(0, 0xe0));
    card.fault = A05_OK;
    REQUIRE(pull(&card, 1, 0, 1, data) == A05_OK);
    REQUIRE(pull(&card, 0, 1, 1, data) == A05_OK && data[0] == 'E');
    REQUIRE(pull(&card, 0, 567296, 2, data) == A05_OK && pattern(2, 0x3c));
    REQUIRE(rd(0, 0xe0) == 3 && !rd(0, Events));
    wr(0, 0xdc, 0x45425331U);
    REQUIRE(!attached(&card) && rd(0, A05_LAB_ID) == A05_LAB_TAG);
    REQUIRE(!rd(0, 0xe0) && !rd(0, 0xf0));
    enum A05_ERROR rc = A05Open(&card);
    wr(0, 0xd8, 0x03000000U | rc);
    REQUIRE(rc == expected && !rd(0, 0xf0));
    if (rc) {
        A05_U32 before = rd(0, 0xe0);
        REQUIRE(!card.ready && card.fault == rc && A05Open(&card) == rc);
        REQUIRE(io(0, 2048, 1).key == 2 && io(1, 2048, 1).key == 2);
        REQUIRE(before == rd(0, 0xe0));
        return 0;
    }
    REQUIRE(card.ready && rd(0, 0xe0) == 6 && rd(0, 0xec) == 67 * 512);
#ifdef A05_TIMER_GUEST
    unsigned timer = *(volatile A05_U32 *)0x46000004UL;
    if (timer) return timedIo(timer);
#endif
    REQUIRE(io(0, 567296, 2).bytes == 1024 && pattern(2, 0x3c));
    REQUIRE(io(0, 128, 128).bytes == 65536 && pattern(128, 0xa5));
    REQUIRE(io(0, 90000000, 8).bytes == 4096 && pattern(8, 0));
    REQUIRE(io(0, A05_SECTORS - 1, 2).asc == 0x21);
    static const A05_U32 protected[][2] = {
        {0, 1}, {1, 1}, {2047, 2}, {534527, 2}, {534528, 1}, {567295, 2},
        {50898943, 2}, {50898944, 1}, {A05_SECTORS - 33, 32}, {A05_SECTORS - 1, 1}
    };
    for (unsigned i = 0; i < sizeof(protected) / sizeof(protected[0]); ++i) {
        A05_RESULT r = io(1, protected[i][0], protected[i][1]);
        REQUIRE(r.key == 7 && r.asc == 0x27 && !r.bytes);
    }
    REQUIRE(rd(0, 0xe0) == 9 && !rd(0, 0xf0));
#ifdef A05_LAB_COW
    static const A05_U32 writable[][3] = {
        {2048, 1, 0x81}, {534400, 128, 0x82}, {567296, 128, 0x83}, {50898943, 1, 0x84}
    };
    for (unsigned i = 0; i < 4; ++i) {
        A05_U32 lba = writable[i][0], n = writable[i][1], v = writable[i][2];
        for (A05_U32 j = 0; j < n * 512; ++j) data[j] = v;
        REQUIRE(io(1, lba, n).bytes == n * 512);
        for (A05_U32 j = 0; j < n * 512; ++j) data[j] = 0;
        REQUIRE(io(0, lba, n).bytes == n * 512 && pattern(n, v));
    }
    REQUIRE(rd(0, 0xe0) == 17 && A05Flush(&card) == A05_OK);
#else
    REQUIRE(io(1, 2048, 1).key == 7 && io(1, 567296, 128).key == 7);
    REQUIRE(rd(0, 0xe0) == 9);
#endif
    REQUIRE(!rd(0, 0xf0) && !rd(0, Events) && idle(&card));
    wr(0, 0xd8, 0x54455354U);
    return 0;
}

void run(void)
{
    unsigned line = test(*(volatile A05_U32 *)0x46000000UL);
    volatile A05_U32 *uart = (volatile A05_U32 *)0x09000000UL;
    const char *msg = line ? "FAIL " : "PASS ";
    while (*msg) *uart = *msg++;
    for (unsigned n = 1000; n; n /= 10) *uart = '0' + (line / n) % 10;
    *uart = '\n';
}
