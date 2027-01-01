// Deliberate clock faults in an isolated freestanding guest. This file is
// never part of a Windows driver, EDK II application or native firmware.
#if !defined(A05_LAB_COW) || !defined(A05_LAB_TIMING)
#error Timer replay requires the timed overlay
#endif
static unsigned scenario, queries;

static A05_U32 syntheticRead(void *ctx, A05_U32 off)
{
    // Freeze command observation but leave all QEMU counters intact.
    if (scenario == 5 && off == Events && queries) return 0;
    return rd(ctx, off);
}

static int syntheticClock(void *ctx, A05_U64 *now)
{
    (void)ctx;
    unsigned index = queries++;
    A05_U64 origin = 2 * card.frequency;
    *now = origin;
    if (!index) return scenario != 1;
    if (index == 1 && scenario >= 6) return 1;
    switch (scenario) {
    case 2: case 6: return 0;
    case 3: case 7: *now -= card.frequency / 10000; break;
    case 4: case 8: case 11: *now += card.frequency; break;
    case 9: *now = ~(A05_U64)0; break;
    case 10: *now += card.frequency - 1; break;
    case 12: *now -= 1; break;
    }
    return 1;
}

static unsigned timedIo(unsigned code)
{
    unsigned tx = code >> 8;
    scenario = code & 255;
    REQUIRE(tx <= 1 && scenario >= 1 && scenario <= 12);
    REQUIRE(card.frequency == 13000000);
    unsigned count = scenario == 11 ? 128U : 8U;
    for (unsigned i = 0; i < count * 512; ++i) data[i] = 0x6d;
    card.time = syntheticClock;
    card.read = syntheticRead;
    A05_RESULT result = io(tx, 567296, count);
    unsigned issued = rd(0, 0xe0);
    REQUIRE(issued == 6U + (scenario != 1) && !rd(0, 0xf0));
    REQUIRE(queries == (scenario == 1 ? 1U : scenario == 5 ? 2049U : scenario >= 6 ? 3U : 2U));
    if (scenario == 10) {
        REQUIRE(card.ready && !card.fault && !result.key && result.bytes == 4096);
        REQUIRE(!rd(0, Events) && idle(&card));
        if (!tx) {
            REQUIRE(pattern(2, 0x3c));
            for (unsigned n = 1024; n < 4096; ++n) REQUIRE(!data[n]);
        }
    } else {
        REQUIRE(result.key == 3 && result.asc == (tx ? 0x0c : 0x11) && !result.bytes);
        REQUIRE(!card.ready && card.fault == A05_TIMER && A05Open(&card) == A05_TIMER);
        // No partial read, retry, flush or clearing of the outstanding command.
        REQUIRE(pattern(count, 0x6d));
        REQUIRE(io(0, 567296, 8).key == 2 && io(1, 567296, 8).key == 2);
        REQUIRE(A05Flush(&card) == A05_NOT_READY && rd(0, 0xe0) == issued);
        REQUIRE(rd(0, Events) == (scenario == 1 ? 0U :
                  (scenario <= 5 || scenario == 11) ? 0x108U : 0x1108U));
    }
    wr(0, 0xd8, 0x544d5200U | card.fault);
    return 0;
}
