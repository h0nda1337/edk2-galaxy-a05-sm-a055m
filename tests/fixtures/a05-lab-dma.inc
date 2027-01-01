/* LABM0002 opt-in QEMU model. Transfer only to the guest's private, pinned
 * 19-page RAM allocation. Never dereference descriptor-provided addresses.
 * The first six commands still use PIO. There is no DMA transmit operation. */
enum {
    D_IDLE, D_CONFIG, D_ENABLED, D_CONTROL, D_ADDRESS, D_COUNT,
    D_ARGUMENT, D_RESPONSE, D_ACTIVE, D_STOPPED, D_CLEARED,
    D_FORGET, D_OFF, D_RESTORE
};

static bool a05_dma_ram(A05LabCard *s, uint32_t base)
{
    const uint32_t extent = 8192 + 65536 + 4096;
    MemoryRegionSection found;
    bool ok;
    if (base < 0x40000000U || base > UINT32_MAX - extent + 1 || (base & 4095) ||
        (s->page && s->page != base)) {
        return false;
    }
    found = memory_region_find(get_system_memory(), base, extent);
    if (!found.mr) {
        return false;
    }
    ok = found.mr == s->ram && memory_region_is_ram(found.mr) &&
         !memory_region_is_ram_device(found.mr) && !found.readonly &&
         found.offset_within_region == base - 0x40000000U &&
         found.offset_within_address_space == base &&
         int128_eq(found.size, int128_make64(extent));
    memory_region_unref(found.mr);
    return ok;
}

static bool a05_dma_bd(const uint8_t *p, uint32_t flags, uint32_t next,
                       uint32_t data, uint32_t length)
{
    unsigned sum = 0;
    for (unsigned i = 0; i < 16; ++i) {
        sum += p[i];
    }
    return (sum & 255) == 255 && (ldl_le_p(p) & ~0xff00U) == flags &&
           ldl_le_p(p + 4) == next && ldl_le_p(p + 8) == data &&
           ldl_le_p(p + 12) == length;
}

static bool a05_dma_deliver(A05LabCard *s)
{
    uint32_t base = s->desc, n = s->remaining, data = base + 8192;
    uint8_t chain[96], check[8], zero[48] = {0};
    uint32_t first = MIN(n, 32768U);
    if (!n || n > sizeof(s->data) || n != s->nr * 512 || s->offset ||
        s->tx || !s->ext || s->stage != 7 || !s->windows ||
        s->opcode != (s->nr == 1 ? 17 : 18) ||
        s->irq != (s->nr == 1 ? 0x100 : 0x108) || !a05_dma_ram(s, base)) {
        return false;
    }
    cpu_physical_memory_read(base, chain, sizeof(chain));
    /* All expected addresses are derived from the one contiguous allocation. */
    if (!a05_dma_bd(chain, 3, base + 28, base + 64, 0) ||
        memcmp(chain + 16, zero, 48) ||
        !a05_dma_bd(chain + 64, first == n, first == n ? 0 : base + 80, data, first) ||
        (first == n ? memcmp(chain + 80, zero, 16) :
         !a05_dma_bd(chain + 80, 1, 0, data + first, n - first))) {
        return false;
    }
    cpu_physical_memory_read(data, check, 8);
    if (ldq_le_p(check) != 0x9bca711f21899452ULL) {
        return false;
    }
    cpu_physical_memory_read(data + n - 8, check, 8);
    if (ldq_le_p(check) != 0x64358ee0de766badULL) {
        return false;
    }
    for (unsigned edge = 0; edge < 2; ++edge) {
        uint8_t guard[128];
        cpu_physical_memory_read(edge ? data + n : data - 128, guard, sizeof(guard));
        for (unsigned i = 0; i < sizeof(guard); ++i) {
            if (guard[i] != (edge ? 0x5a : 0xa5)) {
                return false;
            }
        }
    }
    s->page = base;
    ++s->starts;
    s->phase = D_ACTIVE;
    if (s->fault == 1) {
        s->irq |= 1U << 15;
        return true;
    }
    cpu_physical_memory_write(data, s->data, first - (s->fault == 2 && n == first ? 8 : 0));
    if (first < n) {
        cpu_physical_memory_write(data + first, s->data + first,
                                  n - first - (s->fault == 2 ? 8 : 0));
        ++s->dual;
    }
    if (s->fault == 3) {
        uint8_t wrong = 0;
        cpu_physical_memory_write(data + n, &wrong, 1);
    }
    if (s->fault != 4) {
        chain[0] &= ~1U;
        cpu_physical_memory_write(base, chain, 1);
    }
    s->transferred += n;
    s->read_bytes += n;
    s->dma_bytes += n;
    s->remaining = 0;
    s->irq |= 0x3040;
    return true;
}

/* Intercept only the descriptor protocol. Once the exact CMD17/18 sequence
 * reaches the command register, use the common checked disk-read path. */
static bool a05_dma_step(A05LabCard *s, hwaddr off, uint32_t v)
{
    if (off == 0xd8) {
        return false;
    }
    if (!s->phase && off != 0x00) {
        if (s->stage == 7 && off == 0x34 && (v == 0x02000891 || v == 0x22001092)) {
            a05_lab_bad(s, off, v);
            return true;
        }
        return false;
    }
    if (s->errors || !s->windows || s->stage != 7 || !s->ext || s->tx) {
        a05_lab_bad(s, off, v);
        return true;
    }
    switch (s->phase) {
    case D_IDLE:
        if (off == 0 && v == 0x02200193 && !s->irq && !s->remaining) {
            s->phase = D_CONFIG;
            return true;
        }
        break;
    case D_CONFIG:
        if (off == 0x9c && v == 2) {
            s->phase = D_ENABLED;
            return true;
        }
        break;
    case D_ENABLED:
        if (off == 0x98 && v == 0x6100) {
            s->phase = D_CONTROL;
            return true;
        }
        break;
    case D_CONTROL:
        if (off == 0x90 && a05_dma_ram(s, v)) {
            s->desc = v;
            s->phase = D_ADDRESS;
            return true;
        }
        break;
    case D_ADDRESS:
        if (off == 0x50 && v && v <= 128) {
            s->nr = v;
            s->phase = D_COUNT;
            return true;
        }
        break;
    case D_COUNT:
        if (off == 0x38 && v <= LAB_COUNT - s->nr) {
            s->arg = v;
            s->phase = D_ARGUMENT;
            return true;
        }
        break;
    case D_ARGUMENT:
        if (off == 0x34 && v == (s->nr == 1 ? 0x02000891 : 0x22001092)) {
            s->phase = D_RESPONSE;
            return false;
        }
        break;
    case D_RESPONSE:
        if (off == 0x98 && v == 0x6101 && a05_dma_deliver(s)) {
            return true;
        }
        break;
    case D_ACTIVE:
        if (off == 0x98 && v == 0x6102) {
            if (s->fault != 5) {
                s->phase = D_STOPPED;
            }
            return true;
        }
        break;
    case D_STOPPED:
        if (off == 0xc && s->irq == v && v == (s->nr == 1 ? 0x3140 : 0x3148)) {
            s->irq = 0;
            s->phase = D_CLEARED;
            return true;
        }
        break;
    case D_CLEARED:
        if (off == 0x90 && !v) {
            s->desc = 0;
            s->phase = D_FORGET;
            return true;
        }
        break;
    case D_FORGET:
        if (off == 0x98 && !v) {
            s->phase = D_OFF;
            return true;
        }
        break;
    case D_OFF:
        if (off == 0x9c && !v) {
            s->phase = D_RESTORE;
            return true;
        }
        break;
    case D_RESTORE:
        if (off == 0 && v == 0x0220019b) {
            s->phase = D_IDLE;
            return true;
        }
        break;
    }
    a05_lab_bad(s, off, v);
    return true;
}
