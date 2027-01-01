/* This virtual device exists only with the isolated QCOW2 launcher.
 * Read-only in UEFI, bounded writes to a disposable overlay after EBS.
 * No raw disk, passthrough or alternate storage device. Only the
 * separate DMA model has a private guest receive window. */
#include "system/block-backend.h"
#include "block/block-io.h"
#define LAB_COUNT 122142720U
#define LAB_BASE 0x0ba00000U
typedef struct {
    MemoryRegion io;
#ifdef A05_DMA_MODEL
    MemoryRegion *ram;
    uint32_t phase, desc, page, starts, dual, fault;
    uint64_t dma_bytes;
#endif
    BlockBackend *image;
    uint8_t data[128 * 512];
    uint32_t ntfs_sectors, ntfs_requests, highest;
    uint32_t arg, nr, irq, remaining, offset, opcode, commands;
    uint32_t singles, multis, transferred, errors;
    bool ext, corrupt, windows, tx;
    uint64_t read_bytes, write_bytes;
    uint32_t writes, flushes, stage;
    uint8_t verify[128 * 512];
} A05LabCard;

static void a05_lab_bad(A05LabCard *s, hwaddr off, uint32_t data)
{
    if (s->errors++ == 0) {
        error_report("Virtual card rejected offset 0x%lx value %x at %u + %u",
                     (unsigned long)off, data, s->arg, s->nr);
    }
    s->irq |= 1U << 17;
}

#ifdef A05_DMA_MODEL
#include "a05-lab-dma.inc"
#endif

static bool a05_cow_allow(A05LabCard *s)
{
    uint64_t end = (uint64_t)s->arg + s->nr;
    return s->windows && s->ext && s->stage >= 6 && s->nr > 0 && s->nr <= 128 &&
           ((s->arg >= 2048 && end <= 534528) ||
            (s->arg >= 567296 && end <= 50898944));
}

static void a05_cow_log(A05LabCard *s, uint32_t event)
{
#ifdef A05_DMA_MODEL
    info_report("READDMA event=%08x starts=%u dual=%u bytes=%" PRIu64 " phase=%u",
                event, s->starts, s->dual, s->dma_bytes, s->phase);
#endif
    info_report("COW event=%08x cmd=%u rd=%" PRIu64 " writes=%u wr=%" PRIu64
                " flush=%u ntfs=%u errors=%u", event, s->commands, s->read_bytes,
                s->writes, s->write_bytes, s->flushes, s->ntfs_sectors, s->errors);
}

static uint64_t a05_lab_get(void *opaque, hwaddr off, unsigned size)
{
    A05LabCard *s = opaque;
    uint32_t data = 0;
#ifdef A05_DMA_MODEL
    if (s->windows) {
        switch (off) {
        case 0xf8: return 0x41305744;
        case 0x00: return s->phase ? 0x02200193 : 0x0220019b;
        case 0x8c: return 0;
        case 0x90: return s->desc;
        case 0x98: return s->phase >= D_CONTROL && s->phase < D_OFF ? 0x6100 : 0;
        case 0x9c:
            if (s->phase == D_ACTIVE) {
                return 3;
            }
            return s->phase >= D_ENABLED && s->phase < D_RESTORE ? 2 : 0;
        case 0x14:
            if (s->phase) {
                return 0;
            }
            break;
        case 0x1c:
            if (s->phase) {
                a05_lab_bad(s, off, 0);
                return 0;
            }
            break;
        }
    }
#endif
    switch (off) {
    case 0x00: return 0x0220019b;
    case 0x08: return 1U << 16;
    case 0x0c: return s->irq;
    case 0x10: case 0x3c: case 0x9c: return 0;
    case 0x14: return s->tx ? 0 : MIN(s->remaining, 128U);
    case 0x1c:
        if (s->remaining < 4 || s->tx) {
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
            data = ldl_le_p(s->data + s->offset);
            s->transferred += 4;
            s->read_bytes += 4;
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
    case 0xf4: return s->ntfs_sectors;
    case 0xf8: return s->windows ? 0x41305743 : 0x41303557;
    case 0xd0: return s->windows && !s->errors ? 0x434f5731 : 0;
    case 0xfc: return s->ntfs_requests;
    default: a05_lab_bad(s, off, 0); return UINT32_MAX;
    }
}

static void a05_lab_put(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    A05LabCard *s = opaque;
    uint32_t v = value;
#ifdef A05_DMA_MODEL
    if (a05_dma_step(s, off, v)) {
        return;
    }
#endif
    if (off == 0x0c && !(v & ~0x1108U)) {
        s->irq &= ~v;
        return;
    }
    if (off == 0xd8 && s->windows) {
        if (v == 0x03000000 && s->stage == 6 && !s->errors && !s->irq &&
            !s->remaining && s->read_bytes == 67U * 512U) {
            s->stage = 7; /* driver verified virtual GPT */
        }
        a05_cow_log(s, v);
        return;
    }
    if (off == 0xdc && v == 0x45425331U && !s->windows && s->ext && s->multis &&
        !s->remaining && !s->errors && !s->irq && s->ntfs_sectors && !s->writes) {
        a05_cow_log(s, v);
        s->commands = s->singles = s->multis = s->transferred = 0;
        s->ntfs_sectors = s->ntfs_requests = s->highest = 0;
        s->read_bytes = 0;
        s->windows = true;
        s->ext = false;
        return;
    }
    if (off == 0xd4 && v == 0x464c5331U && s->windows && s->stage == 7 &&
        !s->remaining && !s->errors && !s->irq && !s->tx) {
        if (blk_flush(s->image) < 0) {
            a05_lab_bad(s, off, v);
        } else if (++s->flushes < 5 || !(s->flushes % 128)) {
            a05_cow_log(s, v);
        }
        return;
    }
    if (off == 0x18 && s->tx && s->remaining >= 4 && !s->errors &&
        s->stage == 7 && a05_cow_allow(s) && s->offset + 4 <= sizeof(s->data)) {
        stl_le_p(s->data + s->offset, v);
        s->offset += 4;
        s->remaining -= 4;
        if (!s->remaining) {
            int64_t at = (int64_t)s->arg * 512;
            s->tx = false;
            if (s->offset != s->nr * 512 || !blk_is_writable(s->image) ||
                blk_pwrite(s->image, at, s->offset, s->data, 0) < 0 ||
                blk_pread(s->image, at, s->offset, s->verify, 0) < 0 ||
                memcmp(s->data, s->verify, s->offset)) {
                a05_lab_bad(s, off, 0);
                return;
            }
            s->write_bytes += s->offset;
            s->irq |= 1U << 12;
            if (++s->writes <= 4 || !(s->writes % 2048)) {
                a05_cow_log(s, 0x57000000U | s->opcode);
            }
        }
        return;
    }
    if (s->remaining || s->errors || s->tx) {
        a05_lab_bad(s, off, v);
        return;
    }
    switch (off) {
    case 0x50: s->nr = v; return;
    case 0x38: s->arg = v; return;
    case 0x34: break;
    default: a05_lab_bad(s, off, v); return;
    }
    if (!s->nr || s->nr > 128 || s->irq) {
        a05_lab_bad(s, off, v);
        return;
    }
    if (s->windows && s->stage < 6) {
        static const uint32_t lbas[6] = {0, 0, 1, LAB_COUNT-1, 2, LAB_COUNT-33};
        if (s->arg != lbas[s->stage] || s->nr != (s->stage > 3 ? 32 : 1) ||
            v != (s->stage == 0 ? 0x02000888 : (s->stage > 3 ? 0x22001092 : 0x02000891))) {
            a05_lab_bad(s, off, v);
            return;
        }
        ++s->stage;
    }
    if (v == 0x02000888 && !s->ext && s->nr == 1 && !s->arg) {
        s->ext = true;
        s->offset = 0;
    } else if (s->stage == 7 && a05_cow_allow(s) &&
               ((s->nr == 1 && v == 0x02002898U) || (s->nr > 1 && v == 0x22003099U))) {
        s->tx = true;
        s->offset = 0;
    } else if (s->ext && ((s->nr == 1 && v == 0x02000891) ||
                         (s->nr > 1 && v == 0x22001092))) {
        uint64_t end = (uint64_t)s->arg + s->nr;
        if (end > LAB_COUNT || !s->image ||
            blk_pread(s->image, (int64_t)s->arg * 512,
                      (int64_t)s->nr * 512, s->data, 0) < 0) {
            a05_lab_bad(s, off, v);
            return;
        }
        s->offset = 0;
        if (s->arg >= 567296U && end <= 50898944U) {
            s->ntfs_sectors += s->nr;
            s->ntfs_requests++;
            s->highest = MAX(s->highest, (uint32_t)end - 1);
            if (s->ntfs_requests <= 3 || !(s->ntfs_requests % 1024)) {
                info_report("A05 virtual NTFS request %u, %u sectors, last LBA %u",
                            s->ntfs_requests, s->ntfs_sectors, s->highest);
            }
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
    const char *mode = getenv("A05_VIRTUAL_PIO");
    if (!mode) {
        return;
    }
    struct stat st;
    char backing[PATH_MAX];
    const char *expected = getenv("A05_LAB_BACKING");
    const char *disk = getenv("A05_LAB_DISK");
    if (strcmp(mode, "os-overlay") || !expected || !disk ||
        !g_str_has_suffix(disk, "/test-cow.qcow2") || !g_str_has_suffix(expected, ".qcow2") ||
        lstat(disk, &st) || !S_ISREG(st.st_mode) || st.st_nlink != 1 ||
        lstat(expected, &st) || !S_ISREG(st.st_mode) || st.st_nlink != 1) {
        error_report("Unexpected virtual card profile");
        exit(1);
    }
    s = g_new0(A05LabCard, 1);
#ifdef A05_DMA_MODEL
    const char *fault = getenv("A05_VIRTUAL_READDMA");
    if (!fault || fault[0] < '0' || fault[0] > '5' || fault[1]) {
        error_report("Explicit virtual DMA profile required");
        exit(1);
    }
    s->ram = MACHINE(qdev_get_machine())->ram;
    s->fault = fault[0] - '0';
#endif
    s->image = blk_by_name("labcard");
    if (!s->image || !blk_bs(s->image) || bdrv_is_read_only(blk_bs(s->image)) ||
        g_strcmp0(bdrv_get_format_name(blk_bs(s->image)), "qcow2") ||
        blk_getlength(s->image) != (int64_t)LAB_COUNT * 512) {
        error_report("Expected a lab overlay of 122142720 sectors");
        exit(1);
    }
    bdrv_get_backing_filename(blk_bs(s->image), backing, sizeof(backing));
    if (g_strcmp0(backing, expected) ||
        blk_set_perm(s->image, BLK_PERM_CONSISTENT_READ | BLK_PERM_WRITE,
                     BLK_PERM_CONSISTENT_READ, &error_fatal) < 0 || !blk_is_writable(s->image)) {
        error_report("Expected the selected disposable backing chain");
        exit(1);
    }
    s->nr = 7;
    memory_region_init_io(&s->io, NULL, &a05_lab_ops, s, "a05-virtual-pio", 0x1000);
    memory_region_add_subregion(mem, LAB_BASE, &s->io);
}
