// Replay only. Validate every transmitted word and fail on any unexpected
// transfer, including a request crossing from one allowed range into another.
static void expectWrite(A05_U8 op, unsigned width, unsigned lba, unsigned count, int fua)
{
    A05_U8 cdb[16] = {0};
    unsigned bytes = count * 512;
    unsigned tail = width == 6 ? 3 : (width == 16 ? 9 : 5);
    unsigned before = host.programs;
    unsigned flush = host.flushes;
    cdb[0] = op;
    if (width != 6) cdb[1] = fua ? 8 : 0;
    for (unsigned i = 0; i < (width == 6 ? 3U : 4U); ++i)
        cdb[tail - i] = (A05_U8)(lba >> (i * 8));
    cdb[width == 6 ? 4 : (width == 10 ? 8 : (width == 12 ? 9 : 13))] = (A05_U8)count;
    CHECK(A05Scsi(&card, cdb, width, 1, output + 1, bytes).key == 5);
    CHECK(A05Scsi(&card, cdb, width, 0, NULL, bytes).key == 5);
    CHECK(A05Scsi(&card, cdb, width, 0, output + 1, bytes - 1).key == 5);
    CHECK(host.programs == before && host.flushes == flush);
    A05_RESULT r = A05Scsi(&card, cdb, width, 0, output + 1, bytes);
    CHECK(!r.key && r.bytes == bytes && host.programs == before + 1);
    CHECK(host.arg == lba && host.count == count && host.position == bytes && !host.events);
    CHECK(host.opcode == (count == 1 ? 24U : 25U));
    CHECK(host.flushes == flush + (unsigned)fua);
}

static void testOverlay(void)
{
    static const unsigned ends[] = {2048, 534528, 567296, 50898944};
    static const Fault faults[] = {
        WrongTag, WrongMode, IrqsOn, Busy, DmaBusy, DatLow, Stale, BadCounter,
        Timeout, Frozen, EarlyData, NoCmd, BadR1, BadAuto, DataCrc, LateCrc,
        Stuck, NoOverlay, TxFull, TxRx
    };
    A05_U8 sync[16] = {0x35};
    A05_U8 cdb[16] = {0x8a};
    reset(Good);
    CHECK(A05Open(&card) == A05_OK);
    for (unsigned i = 0; i < sizeof(output); ++i) output[i] = (A05_U8)(i * 33U + i / 256);
    expectWrite(0x0a, 6, 2048, 1, 0);
    expectWrite(0x2a, 10, 534528 - 8, 8, 1);
    expectWrite(0xaa, 12, 567296, 64, 0);
    expectWrite(0x8a, 16, 50898944 - 128, 128, 1);
    CHECK(!A05Scsi(&card, sync, 10, 0, NULL, 0).key);
    sync[0] = 0x91;
    CHECK(!A05Scsi(&card, sync, 16, 0, NULL, 0).key && host.flushes == 4);
    unsigned before = host.writes;
    for (unsigned count = 1; count <= 128; ++count) {
        for (unsigned j = 0; j < 4; ++j) {
            unsigned lba = ends[j] - ((j & 1) ? count - 1 : 1);
            CHECK(A05WriteOverlay(&card, lba, count, output, count * 512) == A05_ARGUMENT);
            for (unsigned i = 0; i < 4; ++i) cdb[9 - i] = (A05_U8)(lba >> (8 * i));
            cdb[13] = (A05_U8)count;
            A05_RESULT r = A05Scsi(&card, cdb, 16, 0, output, count * 512);
            CHECK(!r.bytes && r.key == 7 && r.asc == 0x27);
        }
    }
    cdb[2] = 1;
    CHECK(A05Scsi(&card, cdb, 16, 0, output, 65536).asc == 0x21);
    CHECK(A05WriteOverlay(&card, 2048, 0, output, 0) == A05_ARGUMENT);
    CHECK(A05WriteOverlay(&card, 2048, 129, output, 129 * 512) == A05_ARGUMENT);
    CHECK(A05WriteOverlay(&card, 2048, 1, NULL, 512) == A05_ARGUMENT);
    CHECK(A05WriteOverlay(&card, 2048, 1, output, 511) == A05_ARGUMENT);
    CHECK(A05WriteOverlay(&card, ~0ULL, 1, output, 512) == A05_ARGUMENT);
    CHECK(A05WriteOverlay(&card, 1ULL << 32 | 2048, 1, output, 512) == A05_ARGUMENT);
    CHECK(host.writes == before && !card.fault);
    for (unsigned i = 0; i < sizeof(faults) / sizeof(*faults); ++i) {
        reset(Good);
        CHECK(A05Flush(&card) == A05_NOT_READY);
        CHECK(A05WriteOverlay(&card, 2048, 1, output, 512) == A05_NOT_READY);
        CHECK(A05Open(&card) == A05_OK);
        host.fault = faults[i];
        CHECK(A05WriteOverlay(&card, 2048, 2, output + 1, 1024) != A05_OK);
        CHECK(!card.ready && card.fault && host.polls < 140000);
        if (faults[i] == NoOverlay || faults[i] <= BadCounter) CHECK(!host.programs);
        before = host.writes;
        CHECK(A05WriteOverlay(&card, 2048, 1, output, 512) == A05_NOT_READY);
        CHECK(A05Flush(&card) == A05_NOT_READY && host.writes == before);
    }
    reset(Good);
    CHECK(A05Open(&card) == A05_OK);
    host.fault = FlushError;
    CHECK(A05Flush(&card) == A05_EVENT && !card.ready && card.fault == A05_EVENT);
    reset(NoOverlay);
    CHECK(A05Open(&card) == A05_LAYOUT && host.commands == 6 && !host.programs);
}
