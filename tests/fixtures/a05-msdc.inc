/*
 * QEMU virt fixture for A05 read-only tests. No block backend. This models
 * an already selected eMMC, not its electrical setup or transfer speed.
 * GPL-2.0-or-later, for inclusion in the isolated QEMU build only.
 */
typedef struct {
    MemoryRegion io;
    const char *fault;
    uint8_t *gpt;
    uint32_t cfg, irq, argument, count, response;
    uint32_t opcode, remain, position, reads, requests, ext, bad, words, page;
    bool active;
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
        case 184: result = a05_case(s, "hs200") ? 0x200 : 0x300; break;
        case 192: result = a05_case(s, "old") ? 4 : 8; break;
        case 196: result = 0x57; break;
        case 212: result = a05_case(s, "small") ? 4096 :
                           a05_case(s, "large") ? 244277248 : 122142720; break;
        default: break;
        }
    } else if (pos < 34 * 512) {
        result = ldl_le_p(s->gpt + pos);
    } else if (s->argument == A05_SUPER + 8 || s->argument == A05_SUPER + 16) {
        /* Two synthetic sectors follow the 34 sector GPT in the fixture. */
        unsigned copy = s->argument == A05_SUPER + 8 ? 0 : 1;
        result = ldl_le_p(s->gpt + (34 + copy) * 512 + (pos & 511));
    } else {
        result = 0x5a051234U ^ pos;
        if (a05_case(s, "unstable") && s->requests > 1) {
            result ^= 0x81;
        }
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
        if (a05_case(s, "late-crc")) {
            s->irq |= 1 << 15;
        }
    }
    return result;
}

/* Verify the order, sizes and relative LBAs of the complete workload. */
static bool a05_request_ok(A05Card *s)
{
    uint32_t offset = 0, blocks = 8, index = s->requests;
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
    return s->count == blocks && s->argument == A05_SUPER + 2048 + offset;
}

static uint64_t a05_msdc_read(void *opaque, hwaddr off, unsigned size)
{
    A05Card *s = opaque;
    switch (off) {
    case 0x00: return s->cfg;
    case 0x08: return a05_case(s, "dat0-low") ? 0x01fe0000 : 0x01ff0000;
    case 0x0c: return s->irq;
    case 0x10: return a05_case(s, "queue-on") ? 1 << 28 : 0;
    case 0x14:
        if (a05_case(s, "dirty")) {
            return 0x10000;
        }
        if (a05_case(s, "oversized-fifo") && s->remain) {
            return 129;
        }
        if (a05_case(s, "stall") || (a05_case(s, "short") && s->remain <= 128)) {
            return 0;
        }
        return MIN(s->remain, a05_case(s, "partial") ? 32U : 128U);
    case 0x1c: return a05_card_word(s);
    case 0x30: return a05_case(s, "narrow") ? 0x01010000 : 0x01020000;
    case 0x3c: return (a05_case(s, "busy") || s->active) ? 1 : 0;
    case 0x40: return s->response;
    case 0x50: return s->count;
    case 0x80: return a05_case(s, "auto-error") ? 0x80000900 :
                      a05_case(s, "auto-zero") ? 0 : 0x900;
    case 0x9c: return a05_case(s, "dma") ? 1 : 0;
    /* Test monitor side channel. Not used by the guest. */
    case 0xf00: return 0xa0550001;
    case 0xf04: return s->bad;
    case 0xf08: return s->ext;
    case 0xf0c: return s->reads;
    case 0xf10: return s->requests;
    case 0xf14: return s->words;
    case 0xf18: return s->cfg;
    case 0xf1c: return s->count;
    default: a05_bad(s, off, 0); return 0;
    }
}

static void a05_msdc_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    A05Card *s = opaque;
    uint32_t v = val, cmd, raw;
    switch (off) {
    case 0x00:
        if (((v ^ s->cfg) & ~8U) || s->active) {
            a05_bad(s, off, v);
        } else {
            s->cfg = v;
        }
        return;
    case 0x0c:
        if (v & ~0x0000d738U) {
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
    if (v != raw || s->active || !(s->cfg & 8) || s->irq ||
        (cmd != 8 && cmd != 17 && cmd != 18) || s->count < 1 ||
        s->count > 2048 || ((s->count > 1) != (cmd == 18))) {
        a05_bad(s, off, v);
        return;
    }
    if (cmd == 8) {
        if (s->argument || s->ext++) {
            a05_bad(s, off, v);
            return;
        }
    } else {
        uint64_t end = (uint64_t)s->argument + s->count;
        bool table = (s->reads == 0 && s->argument == 1 && s->count == 1) ||
                     (s->reads == 1 && s->argument == 2 && end == 34);
        bool geometry = (s->reads == 2 || s->reads == 3) && s->count == 1 &&
                        s->argument == A05_SUPER + 8 * (s->reads - 1);
        bool window = s->reads >= 4 && s->argument >= A05_SUPER + 2048 &&
                      end <= A05_SUPER + 2048 + A05_WINDOW && a05_request_ok(s);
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
    if (a05_case(s, "cmd-crc")) {
        s->irq |= 0x400;
        return;
    }
    if (a05_case(s, "no-command")) {
        s->irq = 0;
        return;
    }
    s->opcode = cmd;
    s->position = s->argument * 512;
    s->remain = s->count * 512;
    s->active = true;
    if (a05_case(s, "data-crc")) {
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
    if (!s->fault || !g_file_get_contents(path, (char **)&s->gpt, &len, NULL) ||
        len != 36 * 512) {
        error_report("A05: expected a test case and a synthetic GPT with LP geometry");
        exit(1);
    }
    s->cfg = a05_case(s, "off") ? 0 : a05_case(s, "pio") ? 0x0030008b : 0x00300083;
    if (a05_case(s, "gated")) {
        s->cfg &= ~2U;
    }
    s->irq = a05_case(s, "prior-error") ? 1 << 17 : a05_case(s, "stale") ? 1 << 12 : 0;
    s->count = 7;
    s->page = 8191;
    memory_region_init_io(&s->io, NULL, &a05_msdc_ops, s, "a05-test-msdc", 0x1000);
    memory_region_add_subregion_overlap(mem, 0x11230000, &s->io, 10);
}
