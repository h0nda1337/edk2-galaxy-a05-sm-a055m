/*
 * Private ARM64 test fixture. Read-only PIO over a 58.24 GiB synthetic eMMC.
 * Only the verified 514 MiB WinPE image, compacted with the backup GPT at
 * the end of that file, is visible. No physical MMC address or passthrough.
 */
#define LAB_COUNT 122142720U
#define LAB_FILE 1052672U
#define LAB_BASE 0x0ba00000U
typedef struct {
    MemoryRegion io;
    GMappedFile *file;
    const uint8_t *data;
    uint32_t arg, nr, irq, remaining, opcode, commands;
    uint64_t offset;
    uint32_t singles, multis, transferred, errors;
    bool ext, corrupt, windows, post_crc;
} A05LabCard;

static void a05_lab_bad(A05LabCard *s, hwaddr off, uint32_t data)
{
    if (s->errors++ == 0) {
        error_report("Virtual card rejected offset 0x%lx value %x at %u + %u",
                     (unsigned long)off, data, s->arg, s->nr);
    }
    s->irq |= 1U << 17;
}

static uint64_t a05_lab_get(void *opaque, hwaddr off, unsigned size)
{
    A05LabCard *s = opaque;
    uint32_t data = 0;
    switch (off) {
    case 0x00: return 0x0220019b;
    case 0x08: return 1U << 16;
    case 0x0c: return s->irq;
    case 0x10: case 0x3c: case 0x9c: return 0;
    case 0x14: return MIN(s->remaining, 128U);
    case 0x1c:
        if (s->remaining < 4) {
            a05_lab_bad(s, off, 0);
            return 0;
        }
        if (s->opcode == 8) {
            switch (s->offset) {
            case 176: data = 0x48000000; break;
            case 184: data = 0x100; break;
            case 192: data = 8; break;
            case 196: data = 0x57; break;
            case 212: data = LAB_COUNT; break;
            default: break;
            }
        } else {
            if (s->offset < (LAB_FILE - 33ULL) * 512) {
                data = ldl_le_p(s->data + s->offset);
            } else if (s->offset >= (LAB_COUNT - 33ULL) * 512) {
                data = ldl_le_p(s->data + (s->offset - (LAB_COUNT - LAB_FILE) * 512ULL));
            } /* Unallocated sectors between ESP and backup GPT read as zero. */
            s->transferred += 4;
        }
        s->offset += 4;
        s->remaining -= 4;
        if (!s->remaining) {
            s->irq |= 1U << 12;
        }
        return data;
    case 0x30: return 1U << 17;
    case 0x40: case 0x80: return 0x900;
    case 0x50: return s->nr;
    case 0xe0: return s->commands;
    case 0xe4: return s->singles;
    case 0xe8: return s->multis;
    case 0xec: return s->transferred;
    case 0xf0: return s->errors;
    case 0xf8: return s->windows ? 0x41305752 : 0x41303556;
    default: a05_lab_bad(s, off, 0); return UINT32_MAX;
    }
}

static void a05_lab_put(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    A05LabCard *s = opaque;
    uint32_t v = value;
    if (off == 0x0c && !(v & ~0x1108U)) {
        s->irq &= ~v;
        return;
    }
    if (off == 0xd8 && s->windows) {
        info_report("LAB Windows event=%08x cmd=%u rd=%u multi=%u bytes=%u bad=%u",
                    v, s->commands, s->singles, s->multis, s->transferred, s->errors);
        return;
    }
    if (off == 0xdc && v == 0x45425331U && s->ext && !s->windows &&
        !s->irq && !s->remaining && !s->errors && s->singles && s->multis) {
        info_report("LAB EBS cmd=%u rd=%u multi=%u bytes=%u bad=%u",
                    s->commands, s->singles, s->multis, s->transferred, s->errors);
        s->commands = s->singles = s->multis = s->transferred = 0;
        s->windows = true;
        s->ext = false;
        s->corrupt = s->post_crc;
        return;
    }
    if (s->remaining || s->errors) {
        a05_lab_bad(s, off, v);
        return;
    }
    switch (off) {
    case 0x50: s->nr = v; return;
    case 0x38: s->arg = v; return;
    case 0x34: break;
    default: a05_lab_bad(s, off, v); return;
    }
    if (!s->nr || s->nr > 2048 || s->irq) {
        a05_lab_bad(s, off, v);
        return;
    }
    if (v == 0x02000888 && !s->ext && s->nr == 1 && !s->arg) {
        s->ext = true;
        s->offset = 0;
    } else if (s->ext && ((s->nr == 1 && v == 0x02000891) ||
                         (s->nr > 1 && v == 0x22001092))) {
        uint64_t end = (uint64_t)s->arg + s->nr;
        s->offset = (uint64_t)s->arg * 512;
        if (end > LAB_COUNT) {
            a05_lab_bad(s, off, v);
            return;
        }
        if (s->nr == 1) {
            s->singles++;
        } else {
            s->multis++;
        }
        if (s->corrupt && s->arg >= 2048) {
            s->irq = 1U << 15;
            error_report("Injected lab data CRC at %u", s->arg);
            return;
        }
    } else {
        a05_lab_bad(s, off, v);
        return;
    }
    s->opcode = v & 63;
    if (s->windows && (s->commands < 30 || !(s->commands % 512))) {
        info_report("LAB Windows #%u CMD%u LBA=%u count=%u read=%u bad=%u",
                    s->commands, s->opcode, s->arg, s->nr, s->transferred, s->errors);
    }
    s->commands++;
    s->irq = 0x100 | (s->nr > 1 ? 8 : 0);
    s->remaining = s->nr * 512;
}

static const MemoryRegionOps a05_lab_ops = {
    .read = a05_lab_get,
    .write = a05_lab_put,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void a05_lab_init(MemoryRegion *mem)
{
    A05LabCard *s;
    struct stat st;
    const char *mode = getenv("A05_VIRTUAL_PIO");
    if (!mode) {
        return;
    }
    if ((strcmp(mode, "read") && strcmp(mode, "crc") && strcmp(mode, "postcrc")) ||
        lstat("winpe-lab.bin", &st) || !S_ISREG(st.st_mode) ||
        st.st_size != LAB_FILE * 512ULL || st.st_nlink != 1) {
        error_report("Expected private compact WinPE fixture");
        exit(1);
    }
    s = g_new0(A05LabCard, 1);
    s->file = g_mapped_file_new("winpe-lab.bin", false, NULL);
    if (!s->file || g_mapped_file_get_length(s->file) != LAB_FILE * 512ULL) {
        error_report("Invalid compact WinPE fixture");
        exit(1);
    }
    s->data = (const uint8_t *)g_mapped_file_get_contents(s->file);
    s->corrupt = !strcmp(mode, "crc");
    s->post_crc = !strcmp(mode, "postcrc");
    s->nr = 7;
    memory_region_init_io(&s->io, NULL, &a05_lab_ops, s, "a05-virtual-pio", 0x1000);
    memory_region_add_subregion(mem, LAB_BASE, &s->io);
}
