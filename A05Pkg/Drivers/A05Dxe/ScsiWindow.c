// A fixed, QEMU-only SCSI window into the existing DXE handoff test.
// This translation unit deliberately uses the Windows types, not the private
// DXE A05_CARD type. Link the unmodified CDB decoder and no virtual MMIO code.
#if !defined(A05_QEMU_SCSI) || defined(A05_LAB_COW)
#error Only the read-only SCSI fixture is permitted here
#endif
#include "ScsiWindow.h"
#include "../../../Windows/A05Msdc/Scsi.c"

_Static_assert(A05_MAX_SECTORS == 128 && A05_MAX_BYTES == 65536, "Wrong window");

static int failWindow(A05_WINDOW *w)
{
    w->failed = 1;
    w->logical.ready = 0;
    w->fetch = 0;
    return 0;
}

static int separated(const void *a, __SIZE_TYPE__ na, const void *b, __SIZE_TYPE__ nb)
{
    __UINTPTR_TYPE__ left = (__UINTPTR_TYPE__)a, right = (__UINTPTR_TYPE__)b;
    return left < right ? right - left >= na : left - right >= nb;
}

static int equalBytes(const A05_U8 *a, const A05_U8 *b)
{
    for (A05_U32 i = 0; i < A05_MAX_BYTES; ++i)
        if (a[i] != b[i]) return 0;
    return 1;
}

// This is the decoder's only backend in this target. The caller cannot supply
// an address, a block count, a CDB, a write path or an arbitrary output buffer.
enum A05_ERROR A05Read(A05_CARD *card, A05_U64 lba, A05_U32 blocks,
                       A05_U8 *out, A05_U32 bytes)
{
    if (!card || !card->context || !card->ready || card->fault) return A05_NOT_READY;
    A05_WINDOW *w = card->context;
    if (&w->logical != card || w->failed || !w->fetch || !w->host || w->host->fault ||
        !w->reference || w->host == card || out != card->scratch ||
        lba != A05_PROBE_LBA || blocks != A05_MAX_SECTORS || bytes != A05_MAX_BYTES ||
        !((w->step == 4 && w->calls == 0 && w->verified == 0) ||
          (w->step == 43 && w->calls == 1 && w->verified == 1))) {
        failWindow(w);
        return A05_ARGUMENT;
    }
    A05_WINDOW_FETCH once = w->fetch;
    w->fetch = 0;
    ++w->calls;
    // The original DXE code checks ownership and the exact next step before
    // issuing a single PIO read into a separate, pre-poisoned staging buffer.
    if (!once(w->host, w->step, (A05_U32)lba, blocks) || w->failed || w->host->fault) {
        failWindow(w);
        return A05_EVENT;
    }
    if (!equalBytes(w->host->scratch, w->reference)) {
        w->mismatch = 1;
        failWindow(w);
        return A05_IDENTITY;
    }
    for (A05_U32 i = 0; i < bytes; i++) out[i] = w->host->scratch[i];
    return A05_OK;
}

static int geometry(A05_CARD *c)
{
    static const A05_U8 capacity[10] = {0x25};
    static const A05_U8 mode[6] = {0x1a, 8, 8, 0, 24, 0};
    A05_U8 answer[24];
    A05_RESULT r = A05Scsi(c, capacity, sizeof(capacity), 1, answer, 8);
    if (r.key || r.asc || r.ascq || r.bytes != 8 ||
        be32(answer) != A05_SECTORS - 1 || be32(answer + 4) != 512) return 0;
    r = A05Scsi(c, mode, sizeof(mode), 1, answer, sizeof(answer));
    return !r.key && !r.asc && !r.ascq && r.bytes == 24 && answer[2] == 0x80;
}

int A05CheckWindow(A05_WINDOW *w, A05_PIO_READER *host, const A05_U8 *reference,
                   A05_U32 step, A05_WINDOW_FETCH fetch)
{
    static const A05_U8 read10[10] = {0x28, 0, 0, 0x73, 0x68, 0, 0, 0, 128, 0};
    static const A05_U8 read16[16] = {0x88, 0, 0, 0, 0, 0, 0, 0x73, 0x68, 0, 0, 0, 0, 128, 0, 0};
    if (!w) return 0;
    A05_CARD *c = &w->logical;
    if (!host || !reference || !fetch || w->failed || w->fetch || w->mismatch ||
        !separated(w, sizeof(*w), host, sizeof(*host)) ||
        !separated(w, sizeof(*w), reference, A05_MAX_BYTES) ||
        !separated(host, sizeof(*host), reference, A05_MAX_BYTES) ||
        host->fault || c->fault || c->ready || c->read || c->write || c->time)
        return failWindow(w);
    if (step == 4) {
        if (w->step || w->calls || w->verified || w->host || w->reference || c->context)
            return failWindow(w);
        w->host = host;
        w->reference = reference;
        c->context = w;
    } else if (step != 43 || w->step != 4 || w->calls != 1 || w->verified != 1 ||
               w->host != host || w->reference != reference || c->context != w) {
        return failWindow(w);
    }
    w->step = step;
    c->ready = 1;
    if (!geometry(c)) return failWindow(w);
    for (A05_U32 i = 0; i < A05_MAX_BYTES; i++) {
        c->scratch[i] = (A05_U8)~reference[i];
        host->scratch[i] = (A05_U8)~reference[i];
    }
    w->fetch = fetch;
    A05_RESULT r = A05Scsi(c, step == 4 ? read10 : read16,
                           step == 4 ? sizeof(read10) : sizeof(read16),
                           1, c->scratch, A05_MAX_BYTES);
    c->ready = 0;
    if (r.key || r.asc || r.ascq || r.bytes != A05_MAX_BYTES || w->failed ||
        w->fetch || w->calls != w->verified + 1 || !equalBytes(c->scratch, reference))
        return failWindow(w);
    ++w->verified;
    return 1;
}
