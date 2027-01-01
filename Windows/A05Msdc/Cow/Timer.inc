// Only available in the optional timed LABM0002 build. No raw addresses,
// LBAs, payloads or absolute clock samples are sent to the lab mailbox.
#ifndef A05_LAB_COW
#error Timing diagnostics require the disposable COW fixture
#endif

static enum A05_ERROR reportTimer(A05_CARD *c, A05_U32 tx, A05_U32 reason,
                                  A05_U32 poll, A05_U32 left, A05_U32 seen,
                                  A05_U64 delta)
{
    stop(c, A05_TIMER);
    if (!overlay(c)) return A05_TIMER;

    // Encode progress before attempting any host-side interpretation.
    // Three event bits, 17 bits for 0..65536 remaining bytes. On exhaustion
    // the last poll is past the loop, so no event snapshot is supplied.
    A05_U32 header = 0xd1000000U | (tx << 23) | (reason << 20) | left;
    if (seen & CommandOk) header |= 1U << 17;
    if (seen & AutoOk) header |= 1U << 18;
    if (seen & DataOk) header |= 1U << 19;
    A05_U32 micros = 0;
    if (reason == ClockBackwards || reason == ClockDeadline) {
        // A05Open bounds frequency to 1 kHz..10 GHz. Clamp before scaling.
        A05_U64 hz = c->frequency;
        A05_U64 us = delta >= 17U * hz ? 0xffffffU : delta * 1000000U / hz;
        micros = us > 0xffffffU ? 0xffffffU : (A05_U32)us;
    }
    c->write(c->context, 0xd8, header);
    c->write(c->context, 0xd8, 0xd2000000U | poll);
    c->write(c->context, 0xd8, 0xd3000000U | micros);
    return A05_TIMER;
}
