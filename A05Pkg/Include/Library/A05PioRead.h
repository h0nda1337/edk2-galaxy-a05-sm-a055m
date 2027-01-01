// Single eMMC read engine for the two adapters. Only their respective
// translation units include this implementation. The adapter validates
// the endpoint, the live idle state, buffer and extent before each read.
#ifndef A05_PIO_READ_H
#define A05_PIO_READ_H
#include "A05PioReader.h"

enum {
    Cfg = 0, Pins = 8, Events = 0x0c, Enables = 0x10, Fifo = 0x14, Rx = 0x1c,
    Bus = 0x30, Command = 0x34, Argument = 0x38, Busy = 0x3c, Response = 0x40,
    Blocks = 0x50, AutoResponse = 0x80, DmaStatus = 0x9c,
    AutoOk = 0x08, CommandOk = 0x100, DataOk = 0x1000,
    FixedConfig = 0x0220019b, PollLimit = 131072
};

static int attached(A05_PIO_READER *c);
static int idle(A05_PIO_READER *c);

static enum A05_ERROR stop(A05_PIO_READER *c, enum A05_ERROR error)
{
    c->ready = 0;
    c->fault = error;
    return error;
}

// A virtual adapter can record why the existing deadline failed. The
// default engine simply latches the original error, without any I/O.
enum { ClockStart = 1, ClockSample, ClockBackwards, ClockDeadline, ClockPollLimit };
#ifndef A05_PIO_TIMER_FAILURE
#define A05_PIO_TIMER_FAILURE(c, tx, why, poll, left, seen, delta) stop((c), A05_TIMER)
#endif

static int response(A05_U32 r1)
{
    return (r1 & 0xffffa080U) == 0 && (r1 & 0x1f00U) == 0x900U;
}

static enum A05_ERROR pull(A05_PIO_READER *c, int identify, A05_U32 lba,
                           A05_U32 blocks, A05_U8 *out)
{
    void *ctx = c->context;
    A05_U32 left = blocks * A05_SECTOR_SIZE;
    A05_U32 wanted = CommandOk | DataOk | (blocks > 1 ? AutoOk : 0);
    A05_U32 seen = 0;
    A05_U64 start, now;
    if (!attached(c)) return stop(c, A05_DEVICE);
    if (!idle(c)) return stop(c, A05_BUSY);
    // This reader owns the host only after a clean handoff.
    // Unexpected sticky status is an error, even if it looks like success.
    if (c->read(ctx, Events)) return stop(c, A05_EVENT);
    if (!c->time(ctx, &start))
        return A05_PIO_TIMER_FAILURE(c, 0, ClockStart, 0, left, 0, 0);
    c->write(ctx, Blocks, blocks);
    c->write(ctx, Argument, lba);
    // CMD8, CMD17 or CMD18 with AutoCMD23. Bit 13 (write) is always clear.
    c->write(ctx, Command, identify ? 0x02000888U :
             (blocks == 1 ? 0x02000891U : 0x22001092U));
    for (unsigned poll = 0; poll < PollLimit; ++poll) {
        A05_U32 event = c->read(ctx, Events);
        if (event & ~wanted) return stop(c, A05_EVENT);
        if ((event & CommandOk) && !(seen & CommandOk) && !response(c->read(ctx, Response)))
            return stop(c, A05_RESPONSE);
        if ((event & AutoOk) && !(seen & AutoOk) && !response(c->read(ctx, AutoResponse)))
            return stop(c, A05_RESPONSE);
        seen |= event;
        if ((poll & 63U) == 0 || (seen == wanted && !left)) {
            if (!c->time(ctx, &now))
                return A05_PIO_TIMER_FAILURE(c, 0, ClockSample, poll, left, seen, 0);
            if (now - start >= c->frequency)
                return A05_PIO_TIMER_FAILURE(c, 0, now < start ? ClockBackwards : ClockDeadline,
                                             poll, left, seen, now < start ? start - now : now - start);
        }
        if (left && (seen & CommandOk)) {
            A05_U32 state = c->read(ctx, Fifo);
            A05_U32 count = state & 255U;
            if ((state & 0x80ff0000U) || count > 128 || count > left || (count & 3U))
                return stop(c, A05_FIFO);
            for (A05_U32 n = 0; n < count; n += 4) {
                A05_U32 v = c->read(ctx, Rx);
                *out++ = (A05_U8)v;
                *out++ = (A05_U8)(v >> 8);
                *out++ = (A05_U8)(v >> 16);
                *out++ = (A05_U8)(v >> 24);
            }
            left -= count;
            continue;
        }
        if (!left && seen == wanted && idle(c)) {
            if (c->read(ctx, Events) != wanted) return stop(c, A05_EVENT);
            c->write(ctx, Events, wanted);
            if (c->read(ctx, Events)) return stop(c, A05_EVENT);
            return A05_OK;
        }
    }
    return A05_PIO_TIMER_FAILURE(c, 0, ClockPollLimit, PollLimit, left, 0, 0);
}

#endif
