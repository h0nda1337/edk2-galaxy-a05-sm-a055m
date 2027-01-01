/*
 * QEMU virt fixture for A05 read-only tests. No block backend. This models
 * an already selected eMMC, not its electrical setup or transfer speed.
 * GPL-2.0-or-later, for inclusion in the isolated QEMU build only.
 */
#include "exec/cpu-common.h"
#include "qemu/timer.h"

typedef struct {
    MemoryRegion io;
    MemoryRegion clock_io, pll_io;
    const char *fault;
    uint8_t *gpt;
    uint8_t *sample;
    uint32_t *sample_index;
    uint32_t flip_at;
    uint32_t cfg, irq, argument, count, response;
    uint32_t opcode, remain, position, reads, requests, ext, bad, words, page;
    bool active, dma_test, dma_running;
    bool clock_test, gated, gpt_test, verify_test, system_test, pit_test;
    bool observe_test, pll_test, reopen, tail, rescan, cross, handed;
    uint32_t second, tuning_reads;
    uint32_t path_reads, pll_reads;
    uint32_t window, capacity;
    uint32_t initial_cfg, cfg_reads, clock_on, clock_off;
    uint32_t host_writes, observed_gates, after_enable;
    uint64_t table, mair;
    uint32_t tcr, sctlr, el;
    uint32_t dma_cfg, dma_ctrl, dma_addr, arena, starts, stops;
    /* Optional virtual completion latency for the second half only. */
    bool hold_completion;
    int64_t begin;
    uint32_t delay, pairs, polls, poll_count, second_min, second_max;
} A05Card;

#define A05_SUPER 1490944U
#define A05_WINDOW 524288U

static bool a05_case(A05Card *s, const char *name)
{
    return !strcmp(s->fault, name);
}

static void a05_bad(A05Card *s, hwaddr offset, uint32_t value)
{
    s->bad++;
    if (s->bad == 1) {
        error_report("A05 test: unexpected register access 0x%" HWADDR_PRIx
                     " (value 0x%x)", offset, value);
    }
}

/* The optional reference contains 16 MiB of linear data, then exactly
 * 256 pages in the order of the test. No backing disk is opened. */
static uint32_t a05_window_word(A05Card *s, uint32_t pos)
{
    uint32_t offset = pos - s->window * 512;
    if (!s->sample) {
        return 0x5a051234U ^ pos;
    }
    if (offset >= A05_WINDOW * 512 || !s->sample_index[offset / 4096]) {
        a05_bad(s, 0x1c, pos);
        return 0;
    }
    uint32_t index = s->sample_index[offset / 4096] - 1;
    uint32_t value = ldl_le_p(s->sample + index * 4096 + (offset & 4095));
    /* Model a shared wrong byte, even if both PIO and DMA agree. */
    return value ^ (offset == s->flip_at);
}

/* QX1 is separate from the normal P18 workload. The only new DMA
 * transfers are two independent passes over exactly the 32 backup sectors. Keep the original 802 request counter for the super window. */
static unsigned a05_extra(const A05Card *s)
{
    return s->cross ? 8 : 0;
}

static bool a05_cross_order(const A05Card *s, uint32_t cmd)
{
    static const uint32_t lba[] = {
        122142687, 122142695, 122142703, 122142711,
        122142711, 122142695, 122142703, 122142687
    };
    unsigned index = s->reads - 808;
    return s->cross && !s->handed && cmd == 18 && s->count == 8 &&
           index < ARRAY_SIZE(lba) && s->argument == lba[index] &&
           s->requests == 802 && s->starts == 417 + index &&
           s->stops == s->starts && !s->dma_running && !(s->cfg & 8);
}

/* The second adapter receives a selected PIO card only after all
 * descriptor transfers ended, including register restoration. Its plan
 * is checked separately from the primary workload. */
static bool a05_retired(const A05Card *s)
{
    return s->reopen && s->starts == 417 + a05_extra(s) &&
           s->stops == s->starts && s->requests == 802 &&
           !s->dma_running && s->dma_ctrl == 0x3400 && s->dma_cfg == 0x2000 &&
           s->dma_addr == 0x51234560;
}

/* Expected geometry comes from the case, never from the guest's GPT. */
static uint32_t a05_initial_sectors(A05Card *s)
{
    if (a05_case(s, "compact")) {
        return 13;
    }
    if (s->rescan) {
        return g_str_has_prefix(s->fault, "s18-") ? 14 : 32;
    }
    if (s->tail && (a05_case(s, "ok") || g_str_has_prefix(s->fault, "t17-"))) {
        return 14; /* 55 entries */
    }
    return 32;
}

static bool a05_in_tail(A05Card *s)
{
    if (s->rescan) {
        return s->second >= 5 && s->second <= 40;
    }
    return s->tail ? s->second >= 5 && s->second <= 8 :
                     s->second == 4 || s->second == 5;
}

static bool a05_tail_order(A05Card *s, uint32_t cmd)
{
    uint32_t sectors = a05_initial_sectors(s);
    uint32_t lba = 122142687;
    if (s->rescan) {
        switch (s->second) {
        case 4: case 43: return cmd == 18 && s->count == 128 && s->argument == 7563264;
        case 5: case 40: return cmd == 17 && s->count == 1 && s->argument == 122142719;
        case 6: case 7: return cmd == 18 && s->count == 32 && s->argument == lba;
        case 41: return cmd == 17 && s->count == 1 && s->argument == 1;
        case 42: return cmd == 18 && s->count == 32 && s->argument == 2;
        default:
            return s->second >= 8 && s->second <= 39 && cmd == 17 &&
                   s->count == 1 && s->argument == lba + 39 - s->second;
        }
    }
    if (a05_case(s, "t17-packed")) {
        lba = 122142705;
    } else if (a05_case(s, "t17-pad") || a05_case(s, "t17-add") ||
               a05_case(s, "t17-unused") || a05_case(s, "t17-mixed")) {
        sectors = 32;
    } else if (a05_case(s, "t17-short")) {
        sectors = 13;
    }
    switch (s->second) {
    case 4: return cmd == 18 && s->count == 128 && s->argument == 7563264;
    case 5: case 8: return cmd == 17 && s->count == 1 && s->argument == 122142719;
    case 6: case 7: return cmd == 18 && s->count == sectors && s->argument == lba;
    default: return false;
    }
}

static bool a05_next_read(A05Card *s, uint32_t cmd)
{
    uint32_t second = ++s->second;
    uint32_t short_table = a05_case(s, "compact") ? 13 : 32;
    if (!a05_retired(s) || s->cfg != 0x0220019b || s->reads != 808 + a05_extra(s) + (second > 1 ? second - 2 : 0) ||
        s->ext != (second == 1 ? 1 : 2)) {
        return false;
    }
    if (second == 1) {
        s->ext++;
        return cmd == 8 && s->count == 1 && s->argument == 0;
    }
    s->reads++;
    if (s->tail && second >= 4) {
        return a05_tail_order(s, cmd);
    }
    switch (second) {
    case 2: return cmd == 17 && s->count == 1 && s->argument == 1;
    case 3: return cmd == 18 && s->count == 32 && s->argument == 2;
    case 4: return cmd == 17 && s->count == 1 && s->argument == 122142719;
    case 5: return cmd == 18 && s->count == short_table && s->argument == 122142687;
    case 6: return cmd == 18 && s->count == 128 && s->argument == 7563264;
    default: return false;
    }
}

static uint32_t a05_card_word(A05Card *s)
{
    uint32_t pos = s->position, result = 0;
    if (s->remain < 4) {
        a05_bad(s, 0x1c, pos);
        return 0;
    }
    if (s->opcode == 8) {
        switch (pos) {
        case 12:  result = a05_case(s, "cmdq") ? 0x01000000 : 0; break;
        case 60:  result = a05_case(s, "4k") ? 0x100 : 0; break;
        case 176: result = a05_case(s, "boot-area") ? 0x49000000 : 0x48000000; break;
        case 184: result = a05_case(s, "drive") ? 0x3100 : a05_case(s, "hs200") ? 0x200 :
                           (s->pit_test || g_str_has_prefix(s->fault, "observed")) ? 0x100 : 0x300; break;
        case 192: result = a05_case(s, "old") ? 4 : a05_case(s, "drive") ? 7 : 8; break;
        case 196: result = a05_case(s, "drive") ? 0x17 : 0x57; break;
        case 248: result = a05_case(s, "drive") ? 0xff : s->pll_test ? 10 :
                           s->observe_test ? 3 : 0; break;
        case 212: result = a05_case(s, "small") ? 4096 :
                           a05_case(s, "large") ? 244277248 : 122142720; break;
        default: break;
        }
    } else if (a05_in_tail(s)) {
        /* Above 4 GiB, use the relocated fixture offset, never a byte LBA. */
        if (pos < 36 * 512 || pos >= 69 * 512) {
            a05_bad(s, 0x1c, pos);
            return 0;
        }
        result = ldl_le_p(s->gpt + pos);
        if (s->cross && s->second >= 6 && s->second <= 39 && pos == 48 * 512 &&
            (a05_case(s, "x1-pio") || a05_case(s, "x1-all"))) {
            result ^= 1;
        }
    } else if (pos < 34 * 512) {
        result = ldl_le_p(s->gpt + pos);
        if (s->observe_test && pos >= 512 && pos < 1024) {
            if (a05_case(s, "empty-header")) {
                result = 0;
            } else if (a05_case(s, "erased-header")) {
                result = UINT32_MAX;
            } else if (s->reads == 2 && pos == 512 && a05_case(s, "header-second")) {
                result ^= 1;
            } else if (s->reads == 3 && pos == 1020 && a05_case(s, "header-third")) {
                result ^= 0x80000000U;
            }
        }
    } else if (s->argument == A05_SUPER + 8 || s->argument == A05_SUPER + 16) {
        /* Two synthetic sectors follow the 34 sector GPT in the fixture. */
        unsigned copy = s->argument == A05_SUPER + 8 ? 0 : 1;
        result = ldl_le_p(s->gpt + (34 + copy) * 512 + (pos & 511));
    } else {
        result = a05_window_word(s, pos);
        if (!s->verify_test && a05_case(s, "unstable") && s->requests > 1) {
            result ^= 0x81;
        }
        if (s->verify_test && s->remain == 2048 &&
            ((s->requests == 1 && a05_case(s, "pio-shadow")) ||
             (s->requests == 385 && a05_case(s, "verify-shadow")))) {
            result ^= 1;
        }
    }
    if (s->rescan && s->remain == 4 &&
        ((s->second == 6 && a05_case(s, "s18-flip6")) ||
         (s->second == 7 && a05_case(s, "s18-flip7")) ||
         (s->second == 8 && a05_case(s, "s18-flip8")) ||
         (s->second == 23 && a05_case(s, "s18-flip23")) ||
         (s->second == 39 && a05_case(s, "s18-flip39")) ||
         (s->second == 40 && a05_case(s, "s18-flip40")) ||
         (s->second == 41 && a05_case(s, "s18-flip41")) ||
         (s->second == 42 && a05_case(s, "s18-flip42")) ||
         (s->second == 43 && a05_case(s, "s18-flip43")))) {
        result ^= 1;
    }
    if (s->second &&
        ((s->second == 1 && pos == 212 && a05_case(s, "size-again")) ||
         (s->second == 1 && pos == 184 && a05_case(s, "timing-again")) ||
         (s->second == 2 && pos == 552 && a05_case(s, "changed-primary")) ||
         (s->second == 3 && pos == 1112 && a05_case(s, "changed-array")) ||
         (s->second == 7 && s->remain == 4 && a05_case(s, "t17-retry-table")) ||
         (s->second == 8 && s->remain == 4 && a05_case(s, "t17-retry-header")) ||
         (s->second == (s->tail ? 4 : 6) && s->remain == 4 && a05_case(s, "changed-sample")))) {
        result ^= s->second == 1 && pos == 184 ? 0x100 : 1;
    }
    s->words++;
    s->position += 4;
    s->remain -= 4;
    if (!s->remain) {
        s->active = false;
        if (!a05_case(s, "missing-done")) {
            s->irq |= 1 << 12;
        }
        if (s->opcode == 18 && !a05_case(s, "missing-auto")) {
            s->irq |= 1 << 3;
        }
        if ((s->second == 23 && a05_case(s, "s18-late-single")) ||
            a05_case(s, "late-crc") || (s->second == (s->tail ? 4 : 6) && a05_case(s, "pio-crc"))) {
            s->irq |= 1 << 15;
        }
    }
    return result;
}

/* Verify the order, sizes and relative LBAs of the complete workload. */
static bool a05_request_ok(A05Card *s)
{
    uint32_t offset = 0, blocks = 8, index = s->requests;
    if (s->verify_test && index) {
        if (index <= 384) {
            if (index <= 128) {
                blocks = 256;
                offset = (index - 1) * blocks;
            } else {
                s->page = (1664525U * s->page + 1013904223U) & 65535;
                offset = s->page * 8;
            }
            return s->count == blocks && s->argument == s->window + offset;
        }
        index -= 384;
    }
    if (s->dma_test && index) {
        /* One PIO reference, a DMA comparison, then pairs of halves. */
        if (s->gpt_test) {
            if (index > (s->verify_test ? 4 : 3) * 417) {
                return false;
            }
            index = 1 + (index - 1) % 417;
            if (index == 1) {
                s->page = 8191;
            }
        }
        if (index > 417) {
            return false;
        }
        if (index >= 162) {
            s->page = (1664525U * s->page + 1013904223U) & 65535;
            offset = s->page * 8;
        } else if (index >= 34) {
            blocks = 256;
            offset = (index - 34) * blocks;
        } else if (index >= 2) {
            blocks = 1024;
            offset = (index - 2) * blocks;
        }
        return s->count == blocks && s->argument == s->window + offset;
    }
    if (index > 400) {
        return false;
    } else if (index >= 145) {
        s->page = (1664525U * s->page + 1013904223U) & 65535;
        offset = s->page * 8;
    } else if (index >= 17) {
        blocks = 256;
        offset = (index - 17) * blocks;
    } else if (index >= 1) {
        blocks = 2048;
        offset = (index - 1) * blocks;
    }
    return s->count == blocks && s->argument == s->window + offset;
}

/* Independent check of each byte of the descriptor list. Never issue
 * a memory transaction outside QEMU's fixed 64 MiB SEC pool. */
static bool a05_descriptor(const uint8_t *desc, uint32_t flags,
                           uint32_t next, uint32_t target, uint32_t length)
{
    unsigned i, sum = 0;
    for (i = 0; i < 16; i++) {
        sum += desc[i];
    }
    return (sum & 255) == 255 && (ldl_le_p(desc) & ~0xff00U) == flags &&
           ldl_le_p(desc + 4) == next && ldl_le_p(desc + 8) == target &&
           ldl_le_p(desc + 12) == length;
}

static bool a05_dma_list(A05Card *s, uint32_t dest)
{
    uint8_t desc[320];
    unsigned i, n;
    uint32_t addr = s->dma_addr, left = s->remain;

    if (addr < 0x6a000000 || addr > 0x6e000000 - s->capacity - 16384 || (addr & 4095) ||
        (s->arena && s->arena != addr) || !left || left > 524288 ||
        dest < addr + 8192 || dest > addr + 8192 + s->capacity - left) {
        return false;
    }
    s->arena = addr;
    cpu_physical_memory_read(addr, desc, sizeof(desc));
    if (!a05_descriptor(desc, 3, addr + 28, addr + 64, 0)) {
        return false;
    }
    /* End GPD and padding must be zero, no enhanced DMA commands. */
    for (i = 16; i < 64; i++) {
        if (desc[i]) {
            return false;
        }
    }
    n = (left + 32767) / 32768;
    for (i = 0; i < n; i++) {
        bool last = i + 1 == n;
        uint32_t next = last ? 0 : addr + 64 + (i + 1) * 16;
        uint32_t bytes = MIN(32768U, left);
        if (!a05_descriptor(desc + 64 + 16 * i, last, next, dest, bytes)) {
            return false;
        }
        dest += bytes;
        left -= bytes;
    }
    for (i = 64 + 16 * n; i < sizeof(desc); i++) {
        if (desc[i]) {
            return false;
        }
    }
    return left == 0;
}

static void a05_dma_begin(A05Card *s)
{
    uint32_t target = s->dma_addr + 8192;
    uint8_t buf[4096];
    unsigned i;
    uint8_t owner = 2, wrong = 0;

    /* s->requests includes the present request. Even/odd halves of
     * logical reads must address adjacent halves of the same allocation. */
    bool extra = s->cross && s->starts >= 417;
    unsigned request = extra ? 2 : s->gpt_test ? 2 + (s->starts % 417) : s->requests;
    if (s->system_test && s->starts >= 417 && request >= 3) {
        /* Timed samples must stay in separate, consecutive slots. */
        target += request <= 34 ? (request - 3) * 524288 :
                  request <= 162 ? (request - 35) * 131072 :
                  (request - 163) * 4096;
    } else if (request >= 3 && request <= 34 && !(request & 1)) {
        target += 524288;
    }
    if (!s->dma_test || !s->active || s->dma_running || (s->cfg & 8) ||
        s->opcode != 18 || s->requests < 2 || s->dma_cfg != 0x2002 ||
        s->dma_ctrl != 0x6100 || s->irq != 0x108 || !a05_dma_list(s, target)) {
        a05_bad(s, 0x98, target);
        return;
    }
    s->starts++;
    s->dma_running = true;
    if (a05_case(s, "dma-hang")) {
        return;
    }
    if (a05_case(s, "dma-bd") || a05_case(s, "dma-protect") ||
        a05_case(s, "dma-timeout") || a05_case(s, "dma-crc") ||
        (a05_case(s, "dma-second") && s->starts == 3) ||
        (extra && ((s->starts == 418 && a05_case(s, "x1-crc1")) ||
                   (s->starts == 425 && a05_case(s, "x1-crc8")))) ||
        (a05_case(s, "paired-second-crc") && s->starts == 420)) {
        s->irq |= a05_case(s, "dma-timeout") ? 1 << 14 :
                  a05_case(s, "dma-protect") ? 1 << 19 :
                  a05_case(s, "dma-bd") ? 1 << 17 : 1 << 15;
        return;
    }
    unsigned preflight = s->verify_test ? 417 : 0;
    bool corrupt = a05_case(s, "dma-corrupt") ||
        (a05_case(s, "verify-round1") && s->starts == 418) ||
        (a05_case(s, "round2") && s->starts == preflight + 418) ||
        (a05_case(s, "round3") && s->starts == preflight + 835) ||
        (a05_case(s, "unstable") && s->starts > preflight + 1);
    /* Flip a single bit in the middle, leaving sentinels, CRC interrupt,
     * both guards and descriptor ownership looking successful. */
    bool middle = s->verify_test &&
        ((s->starts == 2 && a05_case(s, "verify-first")) ||
         (s->starts == 3 && a05_case(s, "verify-second")) ||
         (s->starts == 33 && a05_case(s, "verify-last-1m")) ||
         (s->starts == 34 && a05_case(s, "verify-128k")) ||
         (s->starts == 161 && a05_case(s, "verify-last-128k")) ||
         (s->starts == 162 && a05_case(s, "verify-4k")) ||
         (s->starts == 417 && a05_case(s, "verify-last-4k")));
    if (s->system_test) {
        middle |= (s->starts == 419 && a05_case(s, "timed-1m")) ||
                  (s->starts == 450 && a05_case(s, "timed-last-1m")) ||
                  (s->starts == 578 && a05_case(s, "timed-last-128k")) ||
                  (s->starts == 834 && a05_case(s, "timed-last-4k")) ||
                  (s->starts == 995 && a05_case(s, "timed-second")) ||
                  (s->starts == 1668 && a05_case(s, "timed-final"));
    }
    /* Exactly 4096 bytes are copied in a single iteration. A missing
     * interior line deliberately leaves both sentinels untouched. */
    if (extra && (s->count != 8 || s->remain != sizeof(buf) ||
                  s->position < 36 * 512 || s->position > 60 * 512)) {
        a05_bad(s, 0x98, s->position);
        return;
    }
    uint32_t midpoint = s->remain / 2;
    bool first = true;
    while (s->remain) {
        for (i = 0; i < sizeof(buf); i += 4) {
            uint32_t value = extra ? ldl_le_p(s->gpt + s->position + i) :
                                     a05_window_word(s, s->position + i);
            if (extra && ((s->starts == 418 && !i && a05_case(s, "x1-pass1")) ||
                          (s->starts == 422 && i == 4092 && a05_case(s, "x1-pass2")) ||
                          ((s->starts == 419 || s->starts == 423) && i == 2048 &&
                           (a05_case(s, "x1-dma") || a05_case(s, "x1-all"))))) {
                value ^= 1;
            }
            if (corrupt || (middle && s->remain - i == midpoint)) {
                value ^= 1;
            }
            stl_le_p(buf + i, value);
        }
        if (!a05_case(s, "dma-skip") &&
            !(first && s->starts == 2 && a05_case(s, "dma-first")) &&
            !(s->remain == sizeof(buf) && s->starts == 2 && a05_case(s, "dma-tail")) &&
            /* Same offset as the preceding 1 MiB row. Stale data here
             * would pass a comparison without poisoning the full row. */
            !(s->system_test && s->starts == 451 && s->remain == midpoint &&
              a05_case(s, "timed-hole")) &&
            !(s->starts == 419 && first && a05_case(s, "paired-first-short")) &&
            !(s->starts == 419 && s->remain == sizeof(buf) && a05_case(s, "paired-first-tail")) &&
            !(s->starts == 420 && s->remain == midpoint && a05_case(s, "paired-second-hole")) &&
            !(s->starts == 420 && s->remain == sizeof(buf) && a05_case(s, "paired-second-tail")) &&
            !(s->starts == 3 && a05_case(s, "dma-missing-half"))) {
            if (extra && s->starts == 422 && a05_case(s, "x1-hole")) {
                cpu_physical_memory_write(target, buf, 1024);
                cpu_physical_memory_write(target + 1088, buf + 1088, sizeof(buf) - 1088);
            } else {
                cpu_physical_memory_write(target, buf, sizeof(buf));
            }
        }
        first = false;
        s->position += sizeof(buf);
        s->remain -= sizeof(buf);
        target += sizeof(buf);
        s->words += sizeof(buf) / 4;
    }
    if (!a05_case(s, "dma-owner") && !(s->starts == 420 && a05_case(s, "paired-owner")) &&
        !(extra && s->starts == 420 && a05_case(s, "x1-owner"))) {
        cpu_physical_memory_write(s->dma_addr, &owner, 1);
    }
    if (a05_case(s, "dma-left")) {
        cpu_physical_memory_write(s->dma_addr + 8191, &wrong, 1);
    }
    if (a05_case(s, "dma-right")) {
        cpu_physical_memory_write(s->dma_addr + 8192 + s->capacity, &wrong, 1);
    }
    if (s->starts == 419 && a05_case(s, "paired-left")) {
        cpu_physical_memory_write(s->dma_addr + 8192 - 128, &wrong, 1);
    }
    if (s->starts == 420 && a05_case(s, "paired-right")) {
        cpu_physical_memory_write(s->dma_addr + 8192 + s->capacity + 127, &wrong, 1);
    }
    if (s->starts == 420 && a05_case(s, "paired-far")) {
        cpu_physical_memory_write(s->dma_addr + 8192 + s->capacity + 4095, &wrong, 1);
    }
    if (s->system_test && s->starts > 417 && request >= 4 && request <= 34 &&
        !(request & 1) && s->delay) {
        /* Memory is already copied. Only the completion notification is
         * delayed. This is not a cache, clock or physical bus model. */
        s->hold_completion = true;
        s->pairs++;
        s->poll_count = 0;
        s->begin = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    }
    s->irq |= 0x3040;
    s->active = false;
}

static void a05_dma_write(A05Card *s, hwaddr off, uint32_t value)
{
    if (!s->dma_test || s->requests < 1 || (s->cfg & 8)) {
        a05_bad(s, off, value);
        return;
    }
    if (off == 0x98 && value == 0x6102 && s->dma_running) {
        s->stops++;
        if (s->hold_completion) {
            a05_bad(s, off, value);
        }
        if (!a05_case(s, "dma-no-stop") && !(s->starts == 420 && a05_case(s, "paired-stuck")) &&
            !(s->cross && s->starts == 421 && a05_case(s, "x1-stuck"))) {
            s->dma_running = false;
            s->active = false;
            s->remain = 0;
        }
        if (a05_case(s, "dma-late") || (s->starts == 420 && a05_case(s, "paired-late")) ||
            (s->cross && s->starts == 425 && a05_case(s, "x1-late"))) {
            s->irq |= 1 << 15;
        }
        return;
    }
    if (off == 0x98 && value == 0x6101) {
        a05_dma_begin(s);
        return;
    }
    if (s->active || s->dma_running) {
        a05_bad(s, off, value);
        return;
    }
    if (s->verify_test && s->stops == (s->reopen ? 417 + a05_extra(s) : 1668) &&
        ((off == 0x90 && a05_case(s, "restore-addr")) ||
         (off == 0x98 && a05_case(s, "restore-ctrl")) ||
         (off == 0x9c && a05_case(s, "restore-cfg")))) {
        return;
    }
    if (off == 0x90) {
        s->dma_addr = value;
    } else if (off == 0x98 && (value == 0x6100 || value == 0x3400)) {
        s->dma_ctrl = value;
    } else if (off == 0x9c && (value == 0x2002 || value == 0x2000)) {
        s->dma_cfg = a05_case(s, "dma-setup") ? 0x2000 : value;
    } else {
        a05_bad(s, off, value);
    }
}

static uint64_t a05_clock_read(void *opaque, hwaddr off, unsigned size)
{
    A05Card *s = opaque;
    uint32_t flag, raw;
    switch (off) {
    case 0x70: flag = 1; raw = 0xfedc7e72; break;
    case 0x1094: flag = 2; raw = 0xfefefefb; break;
    case 0x10c8: flag = 4; raw = 0x76543210; break;
    default: a05_bad(s, off, 0); return 0;
    }
    if (s->observe_test && s->ext) {
        uint32_t bit;
        if (s->pll_test) {
            if (off == 0x70) {
                raw = a05_case(s, "pll-source") ? 0xfedc0102 : 0xfedc0101;
            }
            if (off == 0x10c8 && !a05_case(s, "pll-gated")) {
                raw &= ~0x200U;
            }
        }
        /* Three disjoint snapshots. No reads in a timed transaction. */
        if (s->ext != (s->handed ? 2 : 1) || s->active || s->dma_running || s->starts != s->stops) {
            a05_bad(s, off, 0);
        }
        if (s->reads == 0 && !s->starts) {
            bit = flag;
        } else if (s->requests == 385 && !s->starts) {
            bit = flag << 3;
            if (off == 0x70 && a05_case(s, "source-before-dma")) {
                raw ^= 0x100;
            }
            if (off == 0x1094 && a05_case(s, "gate-before-dma")) {
                raw ^= 4;
            }
        } else if ((s->requests == 2053 && s->starts == 1668) ||
                   (s->second == (s->rescan ? 43 : s->tail ? 8 : 6) && a05_retired(s))) {
            bit = flag << 6;
            if (off == 0x10c8 && a05_case(s, "gate-after-dma")) {
                raw ^= 0x200;
            }
            if (off == 0x70 && a05_case(s, "source-after-dma")) {
                raw ^= 1;
            }
        } else {
            a05_bad(s, off, 0);
            return 0;
        }
        if (s->path_reads & bit) {
            a05_bad(s, off, 0);
        }
        s->path_reads |= bit;
        if (!s->pll_test && off == 0x70 && a05_case(s, "drive")) {
            raw = 0xdead0103;
        }
        if (off == 0x70 && a05_case(s, "other-selector")) {
            raw ^= s->starts ? 0x4000 : s->reads ? 0x40000 : 0;
        }
        return raw;
    }
    if (!s->clock_test || s->ext || s->reads || (s->observed_gates & flag)) {
        a05_bad(s, off, 0);
    }
    s->observed_gates |= flag;
    return raw;
}

static void a05_clock_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    a05_bad(opaque, off, val);
}

/* The two CON1 fields are synthetic. Enforce the exact read order, with
 * a complete clock path observation immediately preceding each pair. */
static uint64_t a05_pll_read(void *opaque, hwaddr off, unsigned size)
{
    A05Card *s = opaque;
    uint32_t i = s->pll_reads;
    uint32_t word = s->reopen ? 0x020ec4ec : 0x020f6276;
    bool before = i == 2 || i == 3;
    bool after = i == 4 || i == 5;
    if (i >= 6 || s->path_reads != (after ? 511 : before ? 63 : 7) ||
        s->ext != (s->handed ? 2 : 1) || s->active || s->dma_running || s->starts != s->stops ||
        s->starts != (after ? (s->reopen ? 417 + a05_extra(s) : 1668) : 0) ||
        s->requests != (after ? (s->reopen ? 802 : 2053) : before ? 385 : 0) ||
        off != ((i & 1) ? 0x320 : 0x340)) {
        a05_bad(s, off, i);
        return 0;
    }
    s->pll_reads++;
    if (off == 0x320) {
        word = a05_case(s, "pll-split") ? 0x03000000 : 0x02000000;
        if ((before && a05_case(s, "pll-div-before")) ||
            (after && a05_case(s, "pll-div-after"))) {
            word ^= 0x01000000;
        }
        return word | (a05_case(s, "pll-noise") && before ? 0xf8ffffff : 0x00123456);
    }
    if (a05_case(s, "pll-zero")) {
        return 0x02000000;
    }
    if (a05_case(s, "pll-bad")) {
        return UINT32_MAX;
    }
    if ((before && a05_case(s, "pll-change-before")) ||
        (after && a05_case(s, "pll-change-after"))) {
        word ^= 1;
    }
    if (after && a05_case(s, "pll-post-after")) {
        word ^= 0x01000000;
    }
    return word | (a05_case(s, "pll-noise") && after ? 0xf8c00000 : 0x80000000);
}

static const MemoryRegionOps a05_pll_ops = {
    .read = a05_pll_read,
    .write = a05_clock_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .unaligned = false },
};

static const MemoryRegionOps a05_clock_ops = {
    .read = a05_clock_read,
    .write = a05_clock_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .unaligned = false },
};

static uint64_t a05_msdc_read(void *opaque, hwaddr off, unsigned size)
{
    A05Card *s = opaque;
    switch (off) {
    case 0x00:
        if (s->clock_test && !s->cfg_reads) {
            CPUARMState *env = &ARM_CPU(qemu_get_cpu(0))->env;
            s->el = (env->pstate >> 2) & 3;
            s->table = env->cp15.ttbr0_el[s->el];
            s->mair = env->cp15.mair_el[s->el];
            s->tcr = env->cp15.tcr_el[s->el];
            s->sctlr = env->cp15.sctlr_el[s->el];
        }
        s->cfg_reads++;
        if (a05_case(s, "settle") && s->cfg_reads == 5) {
            s->cfg |= 0x80;
        }
        if (a05_case(s, "changing") && s->cfg_reads == 2) {
            s->cfg ^= 0x100;
        }
        if (s->clock_on && !s->clock_off) {
            s->after_enable++;
            if (a05_case(s, "bounce") && s->after_enable == 2) {
                s->cfg &= ~2U;
            }
            if (a05_case(s, "relock") && s->after_enable == 5) {
                s->cfg |= 0x80;
            }
        }
        return s->cfg;
    case 0x04: case 0xb0: case 0xb4: case 0xb8:
        if (!a05_retired(s) || s->active || s->tuning_reads >= 12 ||
            off != (s->tuning_reads % 4 ? 0xac + 4 * (s->tuning_reads % 4) : 4)) {
            a05_bad(s, off, 0);
        }
        ++s->tuning_reads;
        return (0xa5000000U | off) ^ ((s->second == (s->rescan ? 43 : s->tail ? 8 : 6) && a05_case(s, "patch-change")) ||
                (s->handed && a05_case(s, "io-change")));
    case 0x08: return a05_case(s, "dat0-low") ? 0x01fe0000 : 0x01ff0000;
    case 0x0c:
        if (s->hold_completion) {
            int64_t elapsed = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) - s->begin;
            ++s->polls;
            ++s->poll_count;
            if (s->poll_count == 2) {
                s->second_min = MIN(s->second_min, elapsed);
                s->second_max = MAX(s->second_max, elapsed);
            }
            if (elapsed < s->delay) {
                return s->irq & ~0x3040U;
            }
            s->hold_completion = false;
        }
        return s->irq;
    case 0x10:
        if (s->tuning_reads && a05_case(s, "irq-again")) {
            return 0x100;
        }
        return a05_case(s, "queue-on") ? 1 << 28 : 0;
    case 0x14:
        if (a05_case(s, "dirty")) {
            return 0x10000;
        }
        if ((a05_case(s, "oversized-fifo") || (s->second == 2 && a05_case(s, "pio-fifo"))) && s->remain) {
            return 129;
        }
        if (a05_case(s, "stall") || (a05_case(s, "short") && s->remain <= 128)) {
            return 0;
        }
        return MIN(s->remain, a05_case(s, "partial") ? 32U : 128U);
    case 0x1c: return a05_card_word(s);
    case 0x30:
        if (s->handed && a05_case(s, "bus-change")) {
            return 0x02020000;
        }
        return a05_case(s, "narrow") ? 0x01010000 : 0x01020000;
    case 0x3c: return (a05_case(s, "busy") || s->active) ? 1 : 0;
    case 0x40: return s->second == 1 && a05_case(s, "pio-r1") ? 0x80000900 : s->response;
    case 0x50: return s->count;
    case 0x80: return (s->second == 3 && a05_case(s, "pio-auto")) ? 0x800 :
                      a05_case(s, "auto-error") ? 0x80000900 :
                      a05_case(s, "auto-zero") ? 0 : 0x900;
    case 0x8c: return a05_case(s, "dma-high") ? 1 : 0;
    case 0x90: return (a05_case(s, "dma-address") || (s->starts == 419 &&
                       a05_case(s, "paired-address"))) && s->dma_addr != 0x51234560 ?
                      0 : s->dma_addr;
    case 0x98: return a05_case(s, "dma-ctrl") ? 2 : s->dma_ctrl;
    case 0x9c: return s->dma_cfg | (a05_case(s, "dma") || s->dma_running);
    /* Test monitor side channel. Not used by the guest. */
    case 0xf00: return 0xa0550001;
    case 0xf04: return s->bad;
    case 0xf08: return s->ext;
    case 0xf0c: return s->reads;
    case 0xf10: return s->requests;
    case 0xf14: return s->words;
    case 0xf18: return s->cfg;
    case 0xf1c: return s->count;
    case 0xf20: return s->starts;
    case 0xf24: return s->stops;
    case 0xf28: return s->dma_ctrl;
    case 0xf2c: return s->dma_cfg;
    case 0xf30: return s->dma_addr;
    case 0xf34: return s->dma_running;
    case 0xf38: return s->initial_cfg;
    case 0xf3c: return s->host_writes;
    case 0xf40: return s->clock_on;
    case 0xf44: return s->clock_off;
    case 0xf48: return s->observed_gates;
    case 0xf4c: return s->cfg_reads;
    case 0xf50: return s->el;
    case 0xf54: return s->sctlr;
    case 0xf58: return s->tcr;
    case 0xf5c: return (uint32_t)s->table;
    case 0xf60: return s->table >> 32;
    case 0xf64: return (uint32_t)s->mair;
    case 0xf68: return s->mair >> 32;
    case 0xf6c: return s->arena;
    case 0xf70: return s->delay;
    case 0xf74: return s->pairs;
    case 0xf78: return s->polls;
    case 0xf7c: return s->hold_completion;
    case 0xf80: return s->second_min;
    case 0xf84: return s->second_max;
    case 0xf88: return s->path_reads;
    case 0xf8c: return s->pll_reads;
    case 0xf90: return s->second;
    case 0xf94: return s->tuning_reads;
    case 0xf98: return s->handed;
    default: a05_bad(s, off, 0); return 0;
    }
}

static void a05_msdc_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    A05Card *s = opaque;
    uint32_t v = val, cmd, raw;
    s->host_writes++;
    switch (off) {
    case 0x90: case 0x98: case 0x9c:
        a05_dma_write(s, off, v);
        return;
    case 0x00:
        if (s->reopen && s->starts && !(s->cfg & 8) && (v & 8) && (v & 2)) {
            if (s->handed || !a05_retired(s) || s->tuning_reads != 4 || s->irq) {
                a05_bad(s, off, v);
                return;
            }
            s->handed = true;
        }
        if (s->active || s->dma_running || ((v ^ s->cfg) & ~10U)) {
            a05_bad(s, off, v);
        } else if ((v ^ s->cfg) & 2) {
            if (!s->clock_test || !s->gated) {
                a05_bad(s, off, v);
            } else if (v & 2) {
                if (s->clock_on++ || s->cfg != s->initial_cfg ||
                    (s->cfg & 0xa7) != 0x81 || v != (s->cfg | 2) ||
                    s->irq || s->host_writes != 1) {
                    a05_bad(s, off, v);
                }
                if (!a05_case(s, "ignored")) {
                    s->cfg = v;
                }
                if (a05_case(s, "relock") || a05_case(s, "lost")) {
                    s->cfg &= ~0x80U;
                }
            } else {
                if (s->clock_on != 1 || s->clock_off++ ||
                    (v & ~0x80U) != (s->initial_cfg & ~0x80U)) {
                    a05_bad(s, off, v);
                }
                if (!a05_case(s, "undo")) {
                    s->cfg = v;
                }
            }
        } else {
            s->cfg = v;
        }
        return;
    case 0x0c:
        if (v & ~(s->dma_test ? 0x0000f778U : 0x0000d738U)) {
            a05_bad(s, off, v);
        }
        if (!a05_case(s, "stale")) {
            s->irq &= ~v;
        }
        return;
    case 0x38: s->argument = v; return;
    case 0x50: s->count = v; return;
    case 0x34: break;
    default: a05_bad(s, off, v); return;
    }
    cmd = v & 63;
    raw = cmd | 0x02000080U | (cmd == 18 ? 0x20001000U : 0x800U);
    if (v != raw || s->active || s->dma_running || (s->cfg & 0xa7) != 0x83 ||
        ((!(s->cfg & 8)) != (s->dma_test && !s->handed && s->requests >= (s->verify_test ? 385 : 1))) || s->irq ||
        (cmd != 8 && cmd != 17 && cmd != 18) || s->count < 1 ||
        s->count > 2048 || ((s->count > 1) != (cmd == 18))) {
        a05_bad(s, off, v);
        return;
    }
    if (s->handed) {
        if (!a05_next_read(s, cmd)) {
            a05_bad(s, off, v);
            return;
        }
    } else if (cmd == 8) {
        if (s->argument || s->ext++) {
            a05_bad(s, off, v);
            return;
        }
    } else if (s->cross && s->reads >= 808) {
        if (!a05_cross_order(s, cmd)) {
            a05_bad(s, off, v);
            return;
        }
        s->reads++;
    } else {
        uint64_t end = (uint64_t)s->argument + s->count;
        /* Independent expected bounds. Never trust the fixture's header
         * to define the allowed command range. */
        uint32_t array = s->gpt_test && a05_case(s, "shifted") ? 3 : 2;
        uint32_t span = s->gpt_test && a05_case(s, "shifted") ? 25 :
                        (s->gpt_test || s->pit_test) ? a05_initial_sectors(s) : 32;
        uint32_t headers = s->observe_test ? 3 : 1;
        bool table = (s->reads < headers && s->argument == 1 && s->count == 1) ||
                     (s->reads == headers && s->argument == array && s->count == span);
        bool geometry = (s->reads == headers + 1 || s->reads == headers + 2) && s->count == 1 &&
                        s->argument == A05_SUPER + 8 * (s->reads - headers);
        bool window = s->reads >= headers + 3 && s->argument >= s->window &&
                      end <= s->window + A05_WINDOW && a05_request_ok(s);
        if (s->ext != 1 || !(table || geometry || window)) {
            a05_bad(s, off, v);
            return;
        }
        s->reads++;
        s->requests += window;
    }
    s->response = a05_case(s, "r1") ? 0x80000900 :
                  a05_case(s, "locked") ? 0x02000900 : a05_case(s, "zero") ? 0 : 0x900;
    s->irq = 0x100;
    if (a05_case(s, "cmd-timeout")) {
        s->irq = 0x200;
        return;
    }
    if (a05_case(s, "cmd-crc") || (s->starts == 419 && a05_case(s, "paired-command"))) {
        s->irq |= 0x400;
        return;
    }
    if (a05_case(s, "no-command")) {
        s->irq = 0;
        return;
    }
    s->opcode = cmd;
    s->position = (a05_in_tail(s) || (s->cross && !s->handed && s->reads > 808)) ?
                  (36 + (s->argument - 122142687U)) * 512 : s->argument * 512;
    s->remain = s->count * 512;
    s->active = true;
    if (s->dma_test && !(s->cfg & 8)) {
        s->irq |= 1 << 3;
        if (a05_case(s, "dma-early")) {
            s->irq |= 1 << 12;
        }
    }
    if (a05_case(s, "data-crc") || (s->second == (s->tail ? 5 : 4) && a05_case(s, "tail-io")) ||
        (s->second == 6 && a05_case(s, "t17-array-io")) ||
        (s->second == 7 && a05_case(s, "t17-repeat-io")) ||
        (s->second == 8 && a05_case(s, "t17-last-io")) ||
        (s->second == 6 && a05_case(s, "s18-io6")) ||
        (s->second == 7 && a05_case(s, "s18-io7")) ||
        (s->second == 8 && a05_case(s, "s18-io8")) ||
        (s->second == 23 && a05_case(s, "s18-io23")) ||
        (s->second == 39 && a05_case(s, "s18-io39")) ||
        (s->second == 40 && a05_case(s, "s18-io40")) ||
        (s->second == 41 && a05_case(s, "s18-io41")) ||
        (s->second == 42 && a05_case(s, "s18-io42")) ||
        (s->second == 43 && a05_case(s, "s18-io43"))) {
        s->irq |= 1 << 15;
    }
    if (a05_case(s, "data-timeout")) {
        s->irq |= 1 << 14;
    }
    if (a05_case(s, "short")) {
        s->irq |= 1 << 12;
    }
    if (cmd == 18 && a05_case(s, "auto-crc")) {
        s->irq |= 1 << 5;
    }
}

static const MemoryRegionOps a05_msdc_ops = {
    .read = a05_msdc_read,
    .write = a05_msdc_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4, .unaligned = false },
};

static void a05_msdc_init(MemoryRegion *mem)
{
    const char *path = getenv("A05_TEST_GPT");
    A05Card *s;
    gsize len = 0;
    if (!path) {
        return;
    }
    s = g_new0(A05Card, 1);
    s->fault = getenv("A05_TEST_CARD");
    s->reopen = getenv("A05_TEST_REOPEN") != NULL;
    s->tail = s->reopen && getenv("A05_TEST_TAIL") != NULL;
    s->rescan = s->tail && getenv("A05_TEST_RESCAN") != NULL;
    s->cross = s->rescan && getenv("A05_TEST_CROSSCHECK") != NULL;
    if (!s->fault || !g_file_get_contents(path, (char **)&s->gpt, &len, NULL) ||
        len != (s->reopen ? 69 : 36) * 512) {
        error_report("A05: expected a test case and a synthetic GPT with LP geometry");
        exit(1);
    }
    s->clock_test = getenv("A05_TEST_CLOCK") != NULL;
    s->gpt_test = getenv("A05_TEST_GPT9") != NULL;
    s->pit_test = s->reopen || getenv("A05_TEST_PIT_LAYOUT") != NULL;
    s->verify_test = getenv("A05_TEST_VERIFY") != NULL;
    s->system_test = getenv("A05_TEST_SYSTEM") != NULL;
    s->observe_test = getenv("A05_TEST_OBSERVE") != NULL;
    s->pll_test = getenv("A05_TEST_PLL") != NULL;
    const char *delay = getenv("A05_TEST_PAIR_DELAY");
    if (delay) {
        char *end;
        uint64_t value = g_ascii_strtoull(delay, &end, 10);
        if (!s->system_test || strcmp(s->fault, "ok") || *end || !value || value > 2000000) {
            error_report("A05: invalid virtual completion interval");
            exit(1);
        }
        s->delay = value;
        s->second_min = UINT32_MAX;
    }
    s->window = s->system_test ? 7563264U : A05_SUPER + 2048;
    s->capacity = s->system_test ? 16 * MiB : MiB;
    const char *sample = getenv("A05_TEST_SAMPLE");
    if (sample) {
        uint32_t page = 8191;
        if (!s->verify_test || !g_file_get_contents(sample, (char **)&s->sample, &len, NULL) ||
            len != 17 * MiB) {
            error_report("A05: expected the 17 MiB checked reference");
            exit(1);
        }
        s->sample_index = g_new0(uint32_t, 65536);
        for (unsigned i = 0; i < 4096; ++i) {
            s->sample_index[i] = i + 1;
        }
        for (unsigned i = 0; i < 256; ++i) {
            page = (1664525U * page + 1013904223U) & 65535;
            if (page < 4096 && memcmp(s->sample + page * 4096,
                                      s->sample + (4096 + i) * 4096, 4096)) {
                error_report("A05: inconsistent repeated page in the reference");
                exit(1);
            }
            s->sample_index[page] = 4096 + i + 1;
        }
        s->flip_at = a05_case(s, "sample-seq") ? 8 * MiB + 64 :
                     a05_case(s, "sample-rnd") ? 11602U * 4096 + 64 : UINT32_MAX;
    }
    s->gated = a05_case(s, "gated") || (s->clock_test && g_str_has_prefix(s->fault, "gated-"));
    if (s->gated && !a05_case(s, "gated")) {
        s->fault += strlen("gated-");
    }
    s->cfg = a05_case(s, "off") ? 0 : a05_case(s, "pio") ? 0x0030008b : 0x00300083;
    if (s->pit_test || (s->gpt_test && g_str_has_prefix(s->fault, "observed"))) {
        s->gated |= s->pit_test;
        s->cfg = 0x02200199;
    }
    if (s->gated) {
        s->cfg &= ~2U;
    }
    if (a05_case(s, "floating")) {
        s->cfg = UINT32_MAX;
    } else if (a05_case(s, "mode")) {
        s->cfg &= ~1U;
    } else if (a05_case(s, "reset")) {
        s->cfg |= 4;
    } else if (a05_case(s, "voltage")) {
        s->cfg |= 32;
    } else if (a05_case(s, "no-lock") || a05_case(s, "settle")) {
        s->cfg &= ~0x80U;
    }
    s->initial_cfg = s->cfg;
    if (s->clock_test) {
        memory_region_init_io(&s->clock_io, NULL, &a05_clock_ops, s, "a05-test-clocks", 0x2000);
        memory_region_add_subregion_overlap(mem, 0x10000000, &s->clock_io, 10);
    }
    if (s->pll_test) {
        memory_region_init_io(&s->pll_io, NULL, &a05_pll_ops, s, "a05-test-pll", 0x1000);
        memory_region_add_subregion_overlap(mem, 0x1000c000, &s->pll_io, 10);
    }
    s->irq = a05_case(s, "prior-error") ? 1 << 17 : a05_case(s, "stale") ? 1 << 12 : 0;
    s->count = 7;
    s->page = 8191;
    s->dma_test = getenv("A05_TEST_DMA") != NULL;
    s->dma_ctrl = 0x3400;
    s->dma_cfg = 0x2000;
    s->dma_addr = 0x51234560;
    memory_region_init_io(&s->io, NULL, &a05_msdc_ops, s, "a05-test-msdc", 0x1000);
    memory_region_add_subregion_overlap(mem, 0x11230000, &s->io, 10);
}
