// QX1 only. No UEFI protocol, MMIO operation or disk address is provided here.
#if !defined(A05_QEMU_CROSSCHECK) || defined(A05_QEMU_SCSI) || defined(A05_LAB_COW)
#error Only the read-only DMA crosscheck fixture is permitted here
#endif
#include "Crosscheck.h"

_Static_assert(A05_CROSS_LBA == 122142687U && A05_CROSS_PAGE == 8U * A05_SECTOR_SIZE &&
               A05_CROSS_TABLE == 4U * A05_CROSS_PAGE, "Unexpected backup geometry");

static int differs(const A05_U8 *a, const A05_U8 *b)
{
    for (A05_U32 i = 0; i < A05_SECTOR_SIZE; ++i)
        if (a[i] != b[i]) return 1;
    return 0;
}

int A05CrossCapture(A05_CROSS *x, void *context, A05_U8 *page, A05_CROSS_READ read)
{
    static const A05_U8 order[8] = {0, 1, 2, 3, 3, 1, 2, 0};
    if (!x || x->complete || x->active || x->failed || x->compared ||
        !context || !page || !read) return 0;
    x->active = 1;
    for (A05_U32 i = 0; i < 8; ++i) {
        A05_U32 part = order[i];
        A05_U8 *saved = x->table + part * A05_CROSS_PAGE;
        // Invert every byte on the second sweep. A repeated or absent write
        // to a zero-filled cache line must not look like fresh data.
        for (A05_U32 n = 0; n < A05_CROSS_PAGE; ++n)
            page[n] = i < 4 ? 0xA5 : (A05_U8)~saved[n];
        if (!read(context, part, page)) {
            x->active = 0;
            x->failed = 1;
            return 0;
        }
        if (i < 4) {
            for (A05_U32 n = 0; n < A05_CROSS_PAGE; ++n) saved[n] = page[n];
        } else {
            for (A05_U32 n = 0; n < 8; ++n) {
                A05_U32 off = n * A05_SECTOR_SIZE;
                A05_U32 sector = part * 8 + n + 1;
                if (differs(saved + off, page + off)) {
                    if (!x->changes || sector < x->first) x->first = sector;
                    ++x->changes;
                }
            }
        }
        ++x->complete;
    }
    x->active = 0;
    return 1;
}

int A05CrossCompare(A05_CROSS *x, const A05_U8 *pio, A05_U32 size)
{
    if (!x || !pio || size != 3U * A05_CROSS_TABLE || x->complete != 8 ||
        x->failed || x->compared || x->active) return 0;
    for (A05_U32 i = 0; i < 3; ++i) {
        for (A05_U32 off = 0; off < A05_CROSS_TABLE; off += A05_SECTOR_SIZE)
            x->different[i] += differs(x->table + off, pio + off);
        pio += A05_CROSS_TABLE;
    }
    x->compared = 1;
    return 1;
}
