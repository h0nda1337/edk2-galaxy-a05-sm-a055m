// A polled subset of the MT6768 MSDC interface. Read only by default.
// Lab-only. The model hands ownership to this driver at ExitBootServices.
// Compare A05Pkg/Drivers/A05Dxe/Msdc.{h,c} and docs/emmc.md.
#include "Msdc.h"

#ifdef A05_LAB_TIMING
#ifndef A05_LAB_COW
#error Timing diagnostics require the disposable COW fixture
#endif
static enum A05_ERROR reportTimer(A05_CARD *, A05_U32, A05_U32, A05_U32,
                                  A05_U32, A05_U32, A05_U64);
#define A05_PIO_TIMER_FAILURE reportTimer
#endif
#include "../../A05Pkg/Include/Library/A05PioRead.h"

static int attached(A05_CARD *c)
{
    return c->read(c->context, A05_LAB_ID) == A05_LAB_TAG;
}

static A05_U32 le32(const A05_U8 *p)
{
    return p[0] | ((A05_U32)p[1] << 8) | ((A05_U32)p[2] << 16) | ((A05_U32)p[3] << 24);
}

static int lbaIs(const A05_U8 *p, A05_U32 lba)
{
    return le32(p) == lba && le32(p + 4) == 0;
}

static int same(const A05_U8 *a, const A05_U8 *b, A05_U32 n)
{
    for (A05_U32 i = 0; i < n; ++i) {
        if (a[i] != b[i]) return 0;
    }
    return 1;
}

static int empty(const A05_U8 *p, A05_U32 n)
{
    for (A05_U32 i = 0; i < n; ++i) {
        if (p[i]) return 0;
    }
    return 1;
}

// GPT's IEEE CRC32. The four-byte checksum field is zeroed logically.
static A05_U32 crc(const A05_U8 *p, A05_U32 n, int header)
{
    A05_U32 v = ~0U;
    for (A05_U32 i = 0; i < n; ++i) {
        if (!header || i < 16 || i >= 20) v ^= p[i];
        for (unsigned bit = 0; bit < 8; ++bit) {
            v = (v >> 1) ^ ((v & 1) ? 0xedb88320U : 0);
        }
    }
    return ~v;
}

static int idle(A05_CARD *c)
{
    void *ctx = c->context;
    return c->read(ctx, Cfg) == FixedConfig && c->read(ctx, Bus) == (2U << 16) &&
           !c->read(ctx, Enables) && !(c->read(ctx, Busy) & 3U) &&
           !(c->read(ctx, DmaStatus) & 1U) && (c->read(ctx, Pins) & (1U << 16)) &&
           !(c->read(ctx, Fifo) & 0x80ff00ffU);
}

static int headerOk(const A05_U8 *h, int backup)
{
    static const A05_U8 signature[] = "EFI PART";
    const A05_U32 last = A05_SECTORS - 1U;
    return same(h, signature, 8) && le32(h + 8) == 0x10000 &&
           le32(h + 12) == 92 && le32(h + 16) == crc(h, 92, 1) &&
           le32(h + 20) == 0 && lbaIs(h + 24, backup ? last : 1) &&
           lbaIs(h + 32, backup ? 1 : last) && lbaIs(h + 40, 34) &&
           lbaIs(h + 48, last - 33) && !empty(h + 56, 16) &&
           lbaIs(h + 72, backup ? last - 32 : 2) &&
           le32(h + 80) == 128 && le32(h + 84) == 128 && empty(h + 92, 420);
}

#ifdef A05_LAB_COW
#include "Cow/Overlay.inc"
#ifdef A05_LAB_TIMING
#include "Cow/Timer.inc"
#ifdef A05_LAB_DMA
#include "Cow/ReadDma.inc"
#endif
#endif
#else
static int layoutOk(const A05_U8 *p)
{
    // One 512 MiB EFI System Partition on the disposable WinPE fixture.
    static const A05_U8 esp[] = {
        0x28,0x73,0x2a,0xc1,0x1f,0xf8,0xd2,0x11,0xba,0x4b,0x00,0xa0,0xc9,0x3e,0xc9,0x3b
    };
    return same(p, esp, 16) && !empty(p + 16, 16) && lbaIs(p + 32, 2048) &&
           lbaIs(p + 40, 1050623) && empty(p + 128, 16384 - 128);
}
#endif

enum A05_ERROR A05Open(A05_CARD *c)
{
    if (!c || !c->read || !c->write || !c->time ||
        c->frequency < 1000 || c->frequency > 10000000000ULL) return A05_ARGUMENT;
    if (c->fault) return c->fault;
    if (c->ready) return A05_OK;
    A05_U8 *a = c->scratch;
    A05_U8 *b = a + 512;
    A05_U8 *primary = b + 512;
    A05_U8 *backup = primary + 16384;
    if (pull(c, 1, 0, 1, a)) return c->fault;
    if (a[15] || a[30] || a[61] || (a[179] & 7U) || (a[185] & 15U) != 1 ||
        a[192] != 8 || a[196] != 0x57 || le32(a + 212) != A05_SECTORS)
        return stop(c, A05_IDENTITY);
    if (pull(c, 0, 0, 1, a)) return c->fault;
    if (a[510] != 0x55 || a[511] != 0xaa || a[450] != 0xee ||
        le32(a + 454) != 1 || le32(a + 458) != A05_SECTORS - 1 || !empty(a + 462, 48))
        return stop(c, A05_MBR);
    if (pull(c, 0, 1, 1, a) || pull(c, 0, A05_SECTORS - 1, 1, b)) return c->fault;
    if (!headerOk(a, 0) || !headerOk(b, 1) || !same(a + 56, b + 56, 16) ||
        le32(a + 88) != le32(b + 88)) return stop(c, A05_HEADER);
    if (pull(c, 0, 2, 32, primary) || pull(c, 0, A05_SECTORS - 33, 32, backup))
        return c->fault;
    if (crc(primary, 16384, 0) != le32(a + 88) || !same(primary, backup, 16384))
        return stop(c, A05_ARRAY);
#ifdef A05_LAB_COW
    if (!templateOk(a + 56, primary) || !overlay(c)) return stop(c, A05_LAYOUT);
#else
    if (!layoutOk(primary)) return stop(c, A05_LAYOUT);
#endif
    c->ready = 1;
    return A05_OK;
}

enum A05_ERROR A05Read(A05_CARD *c, A05_U64 lba, A05_U32 sectors,
                       A05_U8 *data, A05_U32 bytes)
{
    if (!c || !data || !sectors || sectors > A05_MAX_SECTORS ||
        lba >= A05_SECTORS || sectors > A05_SECTORS - lba ||
        bytes != sectors * A05_SECTOR_SIZE) return A05_ARGUMENT;
    if (!c->ready || c->fault) return A05_NOT_READY;
#ifdef A05_LAB_DMA
    if (dmaRead(c, (A05_U32)lba, sectors)) return c->fault;
#else
    if (pull(c, 0, (A05_U32)lba, sectors, c->scratch)) return c->fault;
#endif
    for (A05_U32 i = 0; i < bytes; ++i) data[i] = c->scratch[i];
    return A05_OK;
}
