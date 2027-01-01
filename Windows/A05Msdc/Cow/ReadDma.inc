// QEMU only. Use the same 28-byte GPD, unowned terminator and 32 KiB
// segments as MsdcDma.c, restricted to a private 64 KiB receive window.
// The adapter retains PIO for discovery and for the existing overlay writes.
enum {
    DmaHigh = 0x8c, DmaAddress = 0x90, DmaControl = 0x98,
    DmaMode = 0x6100, DmaEnabled = 2, DmaEvents = 0x2040,
    DmaSegment = 32768, DmaPayload = 8192, DmaWords = 24, GuardWords = 32
};

static void dmaBarrier(void)
{
#if defined(__aarch64__) || defined(_M_ARM64)
    __asm__ __volatile__("dsb sy" ::: "memory");
#elif defined(A05_DMA_REPLAY)
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
#else
#error Only the ARM64 lab and the isolated replay are supported
#endif
}

static void dmaDescribe(A05_U32 *desc, A05_U32 flags, A05_U32 next,
                        A05_U32 pointer, A05_U32 length)
{
    desc[0] = flags;
    desc[1] = next;
    desc[2] = pointer;
    desc[3] = length;
    A05_U32 sum = 0;
    for (unsigned j = 0; j < 4; ++j)
        for (unsigned shift = 0; shift < 32; shift += 8)
            sum += (desc[j] >> shift) & 255U;
    desc[0] |= (255U - (sum & 255U)) << 8;
}

static void dmaPrepare(A05_DMA_ARENA *d, A05_U32 bytes, A05_U32 *desc)
{
    A05_U32 base = d->bus;
    A05_U32 first = bytes > DmaSegment ? DmaSegment : bytes;
    for (unsigned i = 0; i < DmaWords; ++i) desc[i] = 0;
    dmaDescribe(desc, 3, base + 28, base + 64, 0);
    dmaDescribe(desc + 16, bytes == first, bytes == first ? 0 : base + 80,
                base + DmaPayload, first);
    if (bytes > first) dmaDescribe(desc + 20, 1, 0, base + DmaPayload + first, bytes - first);
    volatile A05_U32 *data = d->memory + DmaPayload / 4;
    volatile A05_U32 *end = data + bytes / 4;
    for (unsigned i = 0; i < GuardWords; ++i) {
        (data - GuardWords)[i] = 0xa5a5a5a5U;
        end[i] = 0x5a5a5a5aU;
    }
    data[0] = 0x21899452U;
    data[1] = 0x9bca711fU;
    end[-2] = 0xde766badU;
    end[-1] = 0x64358ee0U;
    for (unsigned i = 0; i < DmaWords; ++i) d->memory[i] = desc[i];
    dmaBarrier();
}

static int dmaFinished(A05_DMA_ARENA *d, A05_U32 bytes, const A05_U32 *desc)
{
    // Only HWO may change, once, from 1 to 0. Never follow returned pointers.
    if (d->memory[0] != (desc[0] & ~1U)) return 0;
    for (unsigned i = 1; i < DmaWords; ++i)
        if (d->memory[i] != desc[i]) return 0;
    volatile A05_U32 *data = d->memory + DmaPayload / 4;
    volatile A05_U32 *end = data + bytes / 4;
    for (unsigned i = 0; i < GuardWords; ++i)
        if ((data - GuardWords)[i] != 0xa5a5a5a5U || end[i] != 0x5a5a5a5aU) return 0;
    return (data[0] != 0x21899452U || data[1] != 0x9bca711fU) &&
           (end[-2] != 0xde766badU || end[-1] != 0x64358ee0U);
}

// One shared budget for the command and data phases. Events are sticky.
// A completion, including the final one, must arrive inside the deadline.
static enum A05_ERROR dmaWait(A05_CARD *c, A05_U64 start, A05_U32 cmd,
                              int started, A05_U32 bytes)
{
    void *ctx = c->context;
    A05_U32 all = cmd | (started ? DataOk | DmaEvents : 0);
    A05_U32 previous = started ? cmd : 0;
    for (unsigned poll = 0; poll < PollLimit; ++poll) {
        A05_U32 seen = c->read(ctx, Events);
        if ((seen & ~all) || (seen & previous) != previous) return stop(c, A05_EVENT);
        if ((seen & CommandOk) && !(previous & CommandOk) && !response(c->read(ctx, Response)))
            return stop(c, A05_RESPONSE);
        if ((seen & AutoOk) && !(previous & AutoOk) && !response(c->read(ctx, AutoResponse)))
            return stop(c, A05_RESPONSE);
        previous = seen;
        if ((poll & 63U) == 0 || seen == all) {
            A05_U64 now;
            A05_U32 left = (seen & DataOk) ? 0 : bytes;
            if (!c->time(ctx, &now))
                return reportTimer(c, 0, ClockSample, poll, left, seen, 0);
            if (now < start || now - start >= c->frequency)
                return reportTimer(c, 0, now < start ? ClockBackwards : ClockDeadline,
                                   poll, left, seen, now < start ? start - now : now - start);
        }
        if (seen == all) return A05_OK;
    }
    return reportTimer(c, 0, ClockPollLimit, PollLimit, bytes, 0, 0);
}

static int dmaHost(A05_CARD *c, A05_U32 base)
{
    void *ctx = c->context;
    return overlay(c) && c->read(ctx, Cfg) == (FixedConfig & ~8U) &&
           c->read(ctx, Bus) == (2U << 16) && !c->read(ctx, Enables) &&
           !c->read(ctx, DmaHigh) && c->read(ctx, DmaAddress) == base &&
           c->read(ctx, DmaControl) == DmaMode && c->read(ctx, DmaStatus) == DmaEnabled;
}

static enum A05_ERROR dmaRead(A05_CARD *c, A05_U32 lba, A05_U32 blocks)
{
    void *ctx = c->context;
    A05_U32 bytes = blocks * A05_SECTOR_SIZE;
    A05_U32 desc[DmaWords];
    A05_U32 cmd = CommandOk | (blocks > 1 ? AutoOk : 0);
    A05_U32 final = cmd | DataOk | DmaEvents;
    A05_U64 start;
    if (!overlay(c)) return stop(c, A05_DEVICE);
    if (!idle(c) || c->read(ctx, Events) || c->read(ctx, DmaHigh) || c->read(ctx, DmaAddress) ||
        c->read(ctx, DmaControl) || c->read(ctx, DmaStatus)) return stop(c, A05_BUSY);
    A05_DMA_ARENA *d = A05DmaArena(ctx);
    if (!d || !d->memory || d->held || !A05_DMA_ADDRESS_OK(d->bus) ||
        ((A05_U64)d->memory & 4095U)) return stop(c, A05_DEVICE);
    dmaPrepare(d, bytes, desc);
    if (!c->time(ctx, &start)) return reportTimer(c, 0, ClockStart, 0, bytes, 0, 0);
    c->write(ctx, Cfg, FixedConfig & ~8U);
    c->write(ctx, DmaStatus, DmaEnabled);
    c->write(ctx, DmaControl, DmaMode);
    c->write(ctx, DmaAddress, d->bus);
    if (!dmaHost(c, d->bus) || c->read(ctx, Events)) return stop(c, A05_DEVICE);

    c->write(ctx, Blocks, blocks);
    c->write(ctx, Argument, lba);
    c->write(ctx, Command, blocks == 1 ? 0x02000891U : 0x22001092U);
    if (dmaWait(c, start, cmd, 0, bytes)) return c->fault;
    if (!dmaHost(c, d->bus) || c->read(ctx, Events) != cmd) return stop(c, A05_EVENT);
    d->held = 1;
    dmaBarrier();
    c->write(ctx, DmaControl, DmaMode | 1U);
    enum A05_ERROR result = dmaWait(c, start, cmd, 1, bytes);
    // After START even a reported error must meet the STOP contract. Never
    // return the allocation to Storport if ownership is still uncertain.
    if (!attached(c)) return stop(c, A05_DEVICE);
    c->write(ctx, DmaControl, DmaMode | 2U);
    unsigned poll;
    for (poll = 0; poll < PollLimit; ++poll) {
        if (c->read(ctx, DmaControl) == DmaMode &&
            c->read(ctx, DmaStatus) == DmaEnabled) break;
    }
    if (poll == PollLimit) return stop(c, A05_BUSY);
    dmaBarrier();
    if (!dmaHost(c, d->bus)) return stop(c, A05_DEVICE);
    d->held = 0;
    if (result) return result;
    if (c->read(ctx, Events) != final || (c->read(ctx, Fifo) & 0x80ff00ffU) ||
        (c->read(ctx, Busy) & 3U) || !(c->read(ctx, Pins) & (1U << 16)) ||
        !dmaFinished(d, bytes, desc)) return stop(c, A05_EVENT);
    c->write(ctx, Events, final);
    c->write(ctx, DmaAddress, 0);
    c->write(ctx, DmaControl, 0);
    c->write(ctx, DmaStatus, 0);
    c->write(ctx, Cfg, FixedConfig);
    if (!overlay(c) || !idle(c) || c->read(ctx, Events) || c->read(ctx, DmaHigh) ||
        c->read(ctx, DmaAddress) || c->read(ctx, DmaControl) || c->read(ctx, DmaStatus))
        return stop(c, A05_DEVICE);
    volatile A05_U32 *data = d->memory + DmaPayload / 4;
    for (unsigned i = 0; i < bytes; i += 4) {
        A05_U32 word = data[i / 4];
        c->scratch[i] = (A05_U8)word;
        c->scratch[i + 1] = (A05_U8)(word >> 8);
        c->scratch[i + 2] = (A05_U8)(word >> 16);
        c->scratch[i + 3] = (A05_U8)(word >> 24);
    }
    return A05_OK;
}
