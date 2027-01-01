// Exercise the same byte comparison used in QX1. No firmware or host I/O.
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "Crosscheck.h"

#define PAGE A05_CROSS_PAGE
#define TABLE A05_CROSS_TABLE
#define LINE 64U

static A05_CROSS state;
static A05_U8 page[PAGE], first[TABLE], second[TABLE], pio[3 * TABLE];
static unsigned calls, fail, skip, tests;

static int fetch(void *context, A05_U32 part, A05_U8 *data)
{
    const unsigned offset[] = {0, 4096, 8192, 12288, 12288, 4096, 8192, 0};
    assert(context == &state && data == page && calls < 8);
    assert(part < 4 && offset[calls] == part * PAGE);
    assert(state.active && !state.failed && state.complete == calls);
    assert(!A05CrossCapture(&state, &state, page, fetch));
    assert(!A05CrossCompare(&state, pio, sizeof(pio)));
    unsigned pos = offset[calls++];
    if (calls == fail) return 0;
    for (unsigned j = 0; j < PAGE; ++j) {
        unsigned expect = calls <= 4 ? 0xA5 : first[pos+j] ^ 255U;
        assert(data[j] == expect);
        if (calls > 4 && (pos+j)/LINE == skip) continue;
        data[j] = (calls <= 4 ? first : second)[pos+j];
    }
    return 1;
}

static void reset(unsigned pattern)
{
    calls = fail = 0;
    skip = TABLE / LINE;
    memset(&state, 0, sizeof(state));
    for (unsigned i = 0; i < TABLE; ++i)
        first[i] = pattern <= 255 ? pattern : (i * 7 + i / 128 + i / PAGE * 11) & 255;
    memcpy(second, first, TABLE);
    for (unsigned n = 0; n < 3; ++n) memcpy(pio + n * TABLE, first, TABLE);
}

static void compare(unsigned changes, unsigned at, unsigned one, unsigned two, unsigned three)
{
    assert(!A05CrossCompare(&state, pio, sizeof(pio)));
    assert(A05CrossCapture(&state, &state, page, fetch));
    assert(calls == 8 && state.complete == 8 && !state.active && !state.failed);
    assert(!memcmp(first, state.table, TABLE));
    assert(state.changes == changes && state.first == at);
    assert(!A05CrossCapture(&state, &state, page, fetch));
    assert(!A05CrossCompare(&state, NULL, sizeof(pio)));
    assert(!A05CrossCompare(&state, pio, sizeof(pio)-1));
    assert(!A05CrossCompare(&state, pio, sizeof(pio)+1));
    assert(!state.compared && A05CrossCompare(&state, pio, sizeof(pio)));
    assert(state.compared && !A05CrossCompare(&state, pio, sizeof(pio)));
    assert(state.different[0] == one && state.different[1] == two && state.different[2] == three);
    assert(!memcmp(first, state.table, TABLE));
    ++tests;
}

int main(void)
{
    reset(256);
    assert(!A05CrossCapture(NULL, &state, page, fetch));
    assert(!A05CrossCapture(&state, NULL, page, fetch));
    assert(!A05CrossCapture(&state, &state, NULL, fetch));
    assert(!A05CrossCapture(&state, &state, page, NULL));
    assert(!A05CrossCompare(NULL, pio, sizeof(pio)));
    assert(!calls);
    for (unsigned n = 1; n <= 8; ++n) {
        reset(256);
        fail = n;
        assert(!A05CrossCapture(&state, &state, page, fetch));
        assert(state.failed && !state.active && state.complete == n - 1);
        assert(!A05CrossCapture(&state, &state, page, fetch) && calls == n);
        assert(!A05CrossCompare(&state, pio, sizeof(pio)));
    }
    for (unsigned pat = 0; pat <= 256; ++pat) {
        reset(pat);
        compare(0,0,0,0,0);
    }
    for (unsigned line = 0; line < TABLE / LINE; ++line) {
        reset(line & 1 ? 255 : 0);
        skip = line;
        compare(1, line / 8 + 1, 0,0,0);
        for (unsigned edge = 0; edge <= 1; ++edge) {
            unsigned offset = line * LINE + edge * (LINE - 1);
            reset(256);
            second[offset] ^= 0x80;
            compare(1, line / 8 + 1, 0,0,0);
            reset(256);
            first[offset] ^= 1;
            compare(1, line / 8 + 1, 1,1,1);
            for (unsigned i = 0; i < 3; ++i) {
                reset(256);
                pio[i * TABLE + offset] ^= 1;
                compare(0,0, i == 0, i == 1, i == 2);
            }
        }
    }
    reset(0);
    memset(second, 0x5a, TABLE);
    memset(pio, 0x77, TABLE + 513);
    pio[sizeof(pio)-1] ^= 1;
    compare(32,1,32,2,1);
    reset(0);
    second[TABLE-1] = 1;
    second[PAGE + 512] = 1;
    second[PAGE + 513] = 1;
    compare(2,10,0,0,0);
    assert(tests == 3075);
    printf("QX1: %u comparisons and 8 transport stops verified\n", tests);
    return 0;
}
