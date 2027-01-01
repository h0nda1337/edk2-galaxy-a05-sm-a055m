// Exact timer values at the last query of an eight-sector transfer. The
// caller has already checked normal data transfers and all SCSI opcodes.
static A05_U64 initial, final;
static unsigned sample, loseToken;

static int finalClock(void *ctx, A05_U64 *ticks)
{
    if (sample == 2 && loseToken) ((Host *)ctx)->fault = NoOverlay;
    *ticks = sample++ == 2 ? final : initial;
    return 1;
}

static void timedTransfer(unsigned tx, A05_U64 frequency, A05_U64 start, A05_U64 end,
                          unsigned code, unsigned us, unsigned loss)
{
    reset(Good);
    card.frequency = frequency;
    CHECK(A05Open(&card) == A05_OK && !host.diagnostics);
    initial = start;
    final = end;
    sample = 0;
    loseToken = loss;
    card.time = finalClock;
    memset(output, 0x51, sizeof(output));
    enum A05_ERROR error = tx ? A05WriteOverlay(&card, 567296, 8, output + 1, 4096) :
                                A05Read(&card, 567296, 8, output + 1, 4096);
    CHECK(sample == 3 && host.commands == 7 && !host.remaining);
    CHECK(error == (code ? A05_TIMER : A05_OK) && card.fault == error && !!card.ready == !code);
    CHECK(host.diagnostics == (code && !loss ? 3U : 0U));
    CHECK(host.events == (code ? 0x1108U : 0));
    if (host.diagnostics) {
        CHECK(host.words[0] == (0xd10e0000U | (tx << 23) | (code << 20)));
        CHECK(host.words[1] == 0xd2000020U && host.words[2] == (0xd3000000U | us));
    }
    if (code) {
        for (unsigned i = 0; i < sizeof(output); ++i) CHECK(output[i] == 0x51);
        unsigned writes = host.writes;
        CHECK(A05Open(&card) == A05_TIMER);
        CHECK(A05Read(&card, 1, 1, output, 512) == A05_NOT_READY);
        CHECK(A05WriteOverlay(&card, 2048, 1, output + 1, 512) == A05_NOT_READY);
        CHECK(A05Flush(&card) == A05_NOT_READY && host.writes == writes);
    }
}

static void testTimer(void)
{
    static const A05_U64 rates[] = {1000, 13000000, 10000000000ULL};
    for (unsigned tx = 0; tx <= 1; ++tx) {
        for (unsigned i = 0; i < sizeof(rates) / sizeof(*rates); ++i) {
            A05_U64 hz = rates[i], a = hz * 2;
            timedTransfer(tx, hz, a, a + hz - 1, 0, 0, 0);
            timedTransfer(tx, hz, a, a + hz, 4, 1000000, 0);
            timedTransfer(tx, hz, a, a + hz, 4, 1000000, 1);
            timedTransfer(tx, hz, a, a - 1, 3, (unsigned)(1000000 / hz), 0);
            timedTransfer(tx, hz, a, ~(A05_U64)0, 4, 0xffffff, 0);
            timedTransfer(tx, hz, ~(A05_U64)0 - 1, 0, 0, 0, 0);
        }
        timedTransfer(tx, 1000000, 0, 0xfffffe, 4, 0xfffffe, 0);
        timedTransfer(tx, 1000000, 0, 0xffffff, 4, 0xffffff, 0);
        timedTransfer(tx, 1000000, 0, 0x1000000, 4, 0xffffff, 0);
    }
}
