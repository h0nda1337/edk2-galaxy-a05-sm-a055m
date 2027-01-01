
// LABM0002 only. A guest cannot enable this by sending a SCSI command.
// Check the emulator's handoff token, exact synthetic GPT and two writable
// extents. The model independently checks these bounds on every command.
#define LAB_COW_ID 0x434f5731U
#define LAB_FLUSH  0x464c5331U

static int templateOk(const A05_U8 *guid, const A05_U8 *p)
{
    static const A05_U8 disk[] = {
        0x65,0x47,0xdc,0x24,0x59,0xa9,0x75,0x43,0xab,0x24,0x0c,0x0c,0xdd,0x81,0x2c,0x49
    };
    static const A05_U8 entry[][32] = {
        {0x28,0x73,0x2a,0xc1,0x1f,0xf8,0xd2,0x11,0xba,0x4b,0x00,0xa0,0xc9,0x3e,0xc9,0x3b,
         0x9c,0xb4,0x31,0x56,0xb7,0xd1,0x66,0x40,0x90,0x21,0x59,0xdd,0xab,0xfa,0x7e,0x6a},
        {0x16,0xe3,0xc9,0xe3,0x5c,0x0b,0xb8,0x4d,0x81,0x7d,0xf9,0x2d,0xf0,0x02,0x15,0xae,
         0x31,0x52,0xbd,0x0a,0x08,0x70,0xd0,0x44,0xbf,0x35,0xfc,0x19,0x91,0xb5,0x4e,0x91},
        {0xa2,0xa0,0xd0,0xeb,0xe5,0xb9,0x33,0x44,0x87,0xc0,0x68,0xb6,0xb7,0x26,0x99,0xc7,
         0xf2,0x15,0x24,0xc5,0xdd,0x91,0xee,0x45,0xab,0xa5,0xf6,0x9f,0x9e,0x0b,0x88,0xbf}
    };
    static const unsigned first[] = {2048, 534528, 567296, 50898944};
    if (!same(guid, disk, 16)) return 0;
    for (unsigned i = 0; i < 3; ++i, p += 128) {
        if (!same(p, entry[i], 32) || !lbaIs(p + 32, first[i]) ||
            !lbaIs(p + 40, first[i + 1] - 1) || !empty(p + 48, 8)) return 0;
    }
    return empty(p, 16384 - 3 * 128);
}

static int overlay(A05_CARD *c)
{
    return c->read(c->context, A05_LAB_ID) == A05_LAB_TAG &&
           c->read(c->context, 0xd0) == LAB_COW_ID;
}

enum A05_ERROR A05Flush(A05_CARD *c)
{
    if (!c || !c->ready || c->fault) return A05_NOT_READY;
    if (!overlay(c)) return stop(c, A05_DEVICE);
    if (!idle(c) || c->read(c->context, Events)) return stop(c, A05_BUSY);
    // A lab-only synchronous flush of the disposable QCOW2 backend.
    c->write(c->context, 0xd4, LAB_FLUSH);
    if (c->read(c->context, Events) || !overlay(c)) return stop(c, A05_EVENT);
    return A05_OK;
}

enum A05_ERROR A05WriteOverlay(A05_CARD *c, A05_U64 lba, A05_U32 blocks,
                               const A05_U8 *data, A05_U32 bytes)
{
    if (!c || !data || !blocks || blocks > A05_MAX_SECTORS || bytes != blocks * 512U ||
        !((lba >= 2048 && lba <= 534528U - blocks) ||
          (lba >= 567296 && lba <= 50898944U - blocks))) return A05_ARGUMENT;
    if (!c->ready || c->fault) return A05_NOT_READY;
    if (!overlay(c)) return stop(c, A05_DEVICE);
    if (!idle(c)) return stop(c, A05_BUSY);
    void *ctx = c->context;
    A05_U64 start, now;
    A05_U32 wanted = CommandOk | DataOk | (blocks > 1 ? AutoOk : 0);
    if (c->read(ctx, Events)) return stop(c, A05_EVENT);
    if (!c->time(ctx, &start))
        return A05_PIO_TIMER_FAILURE(c, 1, ClockStart, 0, bytes, 0, 0);
    c->write(ctx, Blocks, blocks);
    c->write(ctx, Argument, (A05_U32)lba);
    c->write(ctx, Command, blocks == 1 ? 0x02002898U : 0x22003099U);
    for (unsigned poll = 0; poll < PollLimit; ++poll) {
        A05_U32 event = c->read(ctx, Events);
        if ((event & ~wanted) || (bytes && (event & DataOk))) return stop(c, A05_EVENT);
        if ((poll & 63U) == 0 || !bytes) {
            if (!c->time(ctx, &now))
                return A05_PIO_TIMER_FAILURE(c, 1, ClockSample, poll, bytes, event, 0);
            if (now - start >= c->frequency)
                return A05_PIO_TIMER_FAILURE(c, 1, now < start ? ClockBackwards : ClockDeadline,
                                             poll, bytes, event, now < start ? start - now : now - start);
        }
        if ((event & (wanted ^ DataOk)) != (wanted ^ DataOk)) continue;
        if (!response(c->read(ctx, Response)) ||
            (blocks > 1 && !response(c->read(ctx, AutoResponse)))) return stop(c, A05_RESPONSE);
        if (bytes) {
            A05_U32 fifo = c->read(ctx, Fifo);
            if (fifo & 0x800000ffU) return stop(c, A05_FIFO);
            if (fifo & 0x00ff0000U) continue;
            for (unsigned i = 0; i < 128; i += 4) c->write(ctx, 0x18, le32(data + i));
            bytes -= 128;
            data += 128;
        } else if (event == wanted && idle(c)) {
            if (c->read(ctx, Events) != wanted) return stop(c, A05_EVENT);
            c->write(ctx, Events, wanted);
            if (c->read(ctx, Events)) return stop(c, A05_EVENT);
            return A05_OK;
        }
    }
    return A05_PIO_TIMER_FAILURE(c, 1, ClockPollLimit, PollLimit, bytes, 0, 0);
}
