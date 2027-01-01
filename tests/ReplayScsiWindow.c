// Replay the QEMU-only decoder boundary with no device or filesystem.
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "ScsiWindow.h"
#include "../Windows/A05Msdc/Msdc.h"

static A05_WINDOW window;
static A05_PIO_READER host, other;
static A05_U8 reference[A05_MAX_BYTES], shadow[A05_MAX_BYTES];
static A05_U32 mode, at, calls, expect;

enum { GOOD, DIFFERENT, SHORT, LATE_CRC, IO_FAILED, NESTED };

static int receive(A05_PIO_READER *p, A05_U32 step, A05_U32 start, A05_U32 count)
{
    ++calls;
    assert(p == &host && !host.fault && step == expect);
    assert(start == 7563264 && count == 128);
    assert(!window.fetch && window.logical.ready);
    for (unsigned i = 0; i < A05_MAX_BYTES; ++i) {
        unsigned poison = reference[i] ^ 255U;
        assert(p->scratch[i] == poison && window.logical.scratch[i] == poison);
    }
    if (mode == NESTED)
        assert(!A05CheckWindow(&window, &host, reference, step, receive));
    if (mode == IO_FAILED) return 0;
    memcpy(p->scratch, reference, mode == SHORT ? at : A05_MAX_BYTES);
    if (mode == DIFFERENT) p->scratch[at] ^= 1;
    if (mode == LATE_CRC) p->fault = A05_EVENT;
    return 1;
}

static void setup(void)
{
    memset(&host, 0, sizeof(host));
    memset(&window, 0, sizeof(window));
    mode = GOOD;
    calls = 0;
    expect = 4;
}

static void closed(void)
{
    A05_U32 n = calls;
    assert(!window.fetch && !window.logical.ready);
    assert(!A05CheckWindow(&window, &host, reference, 4, receive));
    assert(!A05CheckWindow(&window, &host, reference, 43, receive));
    assert(window.failed);
    assert(A05Read(&window.logical, 7563264, 128, window.logical.scratch,
                   65536) == A05_NOT_READY);
    assert(n == calls);
}

static void success(A05_U32 step)
{
    expect = step;
    assert(A05CheckWindow(&window, &host, reference, step, receive));
    assert(window.calls == calls && window.verified == (step == 4 ? 1U : 2U));
    assert(window.calls == window.verified && !window.failed && !window.mismatch);
    assert(!window.logical.ready && !window.fetch);
    assert(memcmp(reference, window.logical.scratch, A05_MAX_BYTES) == 0);
}

static void bad_data(A05_U32 step, unsigned error, A05_U32 where)
{
    setup();
    if (step == 43) success(4);
    mode = error;
    expect = step;
    at = where;
    assert(!A05CheckWindow(&window, &host, reference, step, receive));
    assert(window.failed && window.verified == (step == 43));
    assert(window.mismatch == (error == DIFFERENT || error == SHORT));
    assert(calls == window.verified + 1 && window.calls == calls);
    // Nothing staged by the backend may become visible to a failed CDB.
    for (A05_U32 i = 0; i < A05_MAX_BYTES; i++)
        assert((window.logical.scratch[i] ^ (unsigned)reference[i]) == 255U);
    closed();
}

static void invalid_arguments(void)
{
    for (unsigned pass = 0; pass < 2; pass++) {
        const A05_U32 step = pass ? 43 : 4;
        for (unsigned i = 0; i <= 44; ++i) {
            if (i == step) continue;
            setup();
            if (pass) success(4);
            assert(!A05CheckWindow(&window, &host, reference, i, receive));
            assert(calls == pass);
            closed();
        }
        for (unsigned i = 0; i < 13; ++i) {
            setup();
            if (pass) success(4);
            A05_PIO_READER *p = &host;
            const A05_U8 *r = reference;
            A05_WINDOW_FETCH f = receive;
            switch (i) {
            case 0: p = NULL; break;
            case 1: p = &window.logical; break;
            case 2: r = NULL; break;
            case 3: r = host.scratch; break;
            case 4: r = window.logical.scratch; break;
            case 5: r = host.scratch + A05_MAX_BYTES - 1; break;
            case 6: r = window.logical.scratch + A05_MAX_BYTES - 1; break;
            case 7: f = NULL; break;
            case 8: host.fault = A05_EVENT; break;
            case 9: window.logical.ready = 1; break;
            case 10: window.verified = 9; break;
            case 11: window.calls = 9; break;
            case 12: window.logical.fault = A05_TIMER; break;
            }
            assert(!A05CheckWindow(&window, p, r, step, f));
            assert(calls == pass);
            closed();
        }
    }
    setup();
    success(4);
    assert(!A05CheckWindow(&window, &other, reference, 43, receive) && calls == 1);
    closed();
    setup();
    success(4);
    assert(!A05CheckWindow(&window, &host, shadow, 43, receive) && calls == 1);
    closed();
}

static void bound(void)
{
    // Exercise the backend's independent filter even with an open decoder.
    for (unsigned i = 0; i < 10; ++i) {
        setup();
        window.logical.context = &window;
        window.logical.ready = 1;
        window.host = &host;
        window.reference = reference;
        window.fetch = receive;
        window.step = 4;
        A05_U64 lba = 7563264;
        A05_U32 count = 128, bytes = 65536;
        A05_U8 *dst = window.logical.scratch;
        switch (i) {
        case 0: lba--; break;
        case 1: lba++; break;
        case 2: lba += 1ULL << 32; break;
        case 3: lba = ~0ULL; break;
        case 4: count--; bytes -= 512; break;
        case 5: count++; bytes += 512; break;
        case 6: bytes--; break;
        case 7: dst = host.scratch; break;
        case 8: window.step = 43; break;
        case 9: window.calls = 1; break;
        }
        assert(A05Read(&window.logical, lba, count, dst, bytes) == A05_ARGUMENT);
        assert(!calls);
        closed();
    }
    static const A05_U8 denied[] = {0x04,0x0a,0x15,0x2a,0x2e,0x41,0x42,0x48,0x55,0x89,0x8a,0x8e,0x93,0xaa,0xae};
    for (unsigned i = 0; i < sizeof(denied); i++) {
        A05_U8 c[16] = {denied[i], 0, 0, 0x73, 0x68, 0, 0, 0, 128};
        static const unsigned n[] = {6,10,10,0,16,12};
        setup();
        window.logical.ready = 1;
        A05_RESULT r = A05Scsi(&window.logical, c, n[c[0] >> 5], 0, shadow, 65536);
        assert(!r.bytes && r.key == 7 && r.asc == 0x27 && !r.ascq && !calls);
    }
}

int main(void)
{
    for (unsigned i = 0; i < A05_MAX_BYTES; i++)
        reference[i] = (A05_U8)((i * 47 + (i >> 8) * 11 + (i >> 5)) ^ 0xadU);
    memcpy(shadow, reference, sizeof(shadow));
    setup();
    success(4);
    memset(host.scratch, 0x5a, sizeof(host.scratch));
    success(43);
    closed();
    invalid_arguments();
    bound();
    for (unsigned i = 0; i < 2; ++i) {
        unsigned step = i ? 43 : 4;
        for (unsigned p = 0; p < 128; ++p) {
            bad_data(step, DIFFERENT, 512*p);
            bad_data(step, DIFFERENT, 512*p+511);
            bad_data(step, SHORT, 512*p);
        }
        bad_data(step, SHORT, 65535);
        bad_data(step, LATE_CRC, 0);
        bad_data(step, IO_FAILED, 0);
        bad_data(step, NESTED, 0);
    }
    assert(!memcmp(reference, shadow, sizeof(reference)));
    puts("SCSI window PASS, READ10 + READ16, 776 interrupted or altered transfers");
    return 0;
}
