// Minimal direct-access disk, one LUN. No SCSI pass-through to the host.
#include "Msdc.h"

static A05_U32 be16(const A05_U8 *p)
{
    return ((A05_U32)p[0] << 8) | p[1];
}

static A05_U32 be32(const A05_U8 *p)
{
    return (be16(p) << 16) | be16(p + 2);
}

static void put32(A05_U8 *p, A05_U32 n)
{
    for (unsigned i = 0; i < 4; ++i) p[i] = (A05_U8)(n >> (24U - 8U * i));
}

static void copy(A05_U8 *p, const char *src, A05_U32 n)
{
    for (A05_U32 i = 0; i < n; ++i) p[i] = (A05_U8)src[i];
}

static A05_RESULT result(A05_U32 bytes, A05_U8 key, A05_U8 asc)
{
    A05_RESULT r = { bytes, key, asc, 0 };
    return r;
}

static A05_RESULT readBlocks(A05_CARD *card, A05_U64 lba, A05_U32 count,
                             int dataIn, A05_U8 *data, A05_U32 bytes)
{
    if (lba >= A05_SECTORS || count > A05_SECTORS - lba)
        return result(0, 5, 0x21); // LBA out of range
    if (!count && !bytes) return result(0, 0, 0);
    if (!dataIn || !data || count > A05_MAX_SECTORS || bytes != count * A05_SECTOR_SIZE)
        return result(0, 5, 0x24);
    if (A05Read(card, lba, count, data, bytes)) return result(0, 3, 0x11);
    return result(bytes, 0, 0);
}

A05_RESULT A05Scsi(A05_CARD *card, const A05_U8 *c, A05_U32 length,
                   int dataIn, A05_U8 *data, A05_U32 bytes)
{
    static const A05_U8 sizes[] = { 6, 10, 10, 0, 16, 12, 0, 0 };
    A05_U8 reply[96] = {0};
    A05_U32 n = 0, allocation = 0;
    const A05_RESULT invalid = { 0, 5, 0x24, 0 };
    if (!card || !c || !length || length != sizes[c[0] >> 5]) return invalid;
    if (card->fault || !card->ready) return result(0, 2, 0x04);
    switch (c[0]) {
    case 0x00: // Test unit ready
    case 0x1b: // Start/stop
    case 0x1e: // Prevent/allow removal
#ifdef A05_LAB_COW
        return bytes ? invalid : result(0, 0, 0);
    case 0x35: // Synchronize cache
    case 0x91:
        if (bytes) return invalid;
        return A05Flush(card) ? result(0, 3, 0x0c) : result(0, 0, 0);
#else
    case 0x35: // Synchronize cache
    case 0x91:
        return bytes ? invalid : result(0, 0, 0);
#endif
    case 0x03: // Fixed-format request sense, automatic sense on errors
        if (c[1] & 1U) return invalid;
        reply[0] = 0x70;
        reply[7] = 10;
        n = 18;
        allocation = c[4];
        break;
    case 0x12: // Inquiry
        allocation = be16(c + 3);
        if (c[1] & ~1U) return invalid;
        if (!(c[1] & 1U)) {
            if (c[2]) return invalid;
            reply[2] = 6;
            reply[3] = 2;
            reply[4] = 31;
            copy(reply + 8, "A05LAB  ", 8);
#ifdef A05_LAB_COW
            copy(reply + 16, "MSDC PIO COW    ", 16);
#else
            copy(reply + 16, "MSDC PIO RO     ", 16);
#endif
            copy(reply + 32, "0001", 4);
            n = 36;
        } else {
            reply[1] = c[2];
            switch (c[2]) {
            case 0:
                reply[3] = 3;
                reply[5] = 0x80;
                reply[6] = 0x83;
                n = 7;
                break;
            case 0x80:
                reply[3] = 12;
                copy(reply + 4, "MSDC00000001", 12);
                n = 16;
                break;
            case 0x83:
                reply[3] = 24;
                reply[4] = 2; // ASCII
                reply[5] = 1; // T10 vendor designator
                reply[7] = 20;
                copy(reply + 8, "A05LAB  MSDC00000001", 20);
                n = 28;
                break;
            default: return invalid;
            }
        }
        break;
    case 0x1a:
    case 0x5a: { // Mode sense 6/10, caching page, write-protect bit
        int ten = c[0] == 0x5a;
        A05_U32 page = c[2] & 63U;
        if ((page != 8 && page != 0x3f) || c[3] || (c[2] >> 6) == 3) return invalid;
        allocation = ten ? be16(c + 7) : c[4];
#ifdef A05_LAB_COW
        reply[ten ? 3 : 2] = 0;
#else
        reply[ten ? 3 : 2] = 0x80;
#endif
        n = ten ? 8 : 4;
        if (!(c[1] & 8U)) {
            reply[n - 1] = 8;
            reply[n + 6] = 2; // 512 bytes/sector
            n += 8;
        }
        reply[n] = 8;
        reply[n + 1] = 18;
        n += 20;
        reply[ten ? 1 : 0] = (A05_U8)(n - (ten ? 2 : 1));
        break;
    }
    case 0x25: // Read capacity 10
        put32(reply, A05_SECTORS - 1);
        put32(reply + 4, A05_SECTOR_SIZE);
        n = allocation = 8;
        break;
    case 0x9e: // Read capacity 16
        if (c[1] != 0x10) return invalid;
        put32(reply + 4, A05_SECTORS - 1);
        put32(reply + 8, A05_SECTOR_SIZE);
        n = 32;
        allocation = be32(c + 10);
        break;
    case 0xa0: // Report LUNS
        if (c[2] > 2) return invalid;
        if (c[2] != 1) reply[3] = 8;
        n = 8U + reply[3];
        allocation = be32(c + 6);
        break;
    case 0x08:
        return readBlocks(card, be32(c) & 0x1fffffU, c[4] ? c[4] : 256U, dataIn, data, bytes);
    case 0x28:
    case 0xa8:
    case 0x88: {
        if (c[1] & ~0x18U) return invalid; // Allow DPO and FUA
        A05_U64 lba = be32(c + 2);
        A05_U32 count = c[0] == 0x28 ? be16(c + 7) : be32(c + (c[0] == 0x88 ? 10 : 6));
        if (c[0] == 0x88) lba = (lba << 32) | be32(c + 6);
        return readBlocks(card, lba, count, dataIn, data, bytes);
    }
#ifdef A05_LAB_COW
    case 0x0a:
    case 0x2a:
    case 0xaa:
    case 0x8a: {
        if (dataIn || !data || (c[0] != 0x0a && (c[1] & ~0x18U))) return invalid;
        A05_U64 lba = c[0] == 0x0a ? (be32(c) & 0x1fffffU) : be32(c + 2);
        A05_U32 count = c[0] == 0x0a ? (c[4] ? c[4] : 256U) :
                        (c[0] == 0x2a ? be16(c + 7) : be32(c + (c[0] == 0x8a ? 10 : 6)));
        if (c[0] == 0x8a) lba = (lba << 32) | be32(c + 6);
        if (lba >= A05_SECTORS || count > A05_SECTORS - lba) return result(0, 5, 0x21);
        if (count > A05_MAX_SECTORS || bytes != count * A05_SECTOR_SIZE) return invalid;
        enum A05_ERROR error = A05WriteOverlay(card, lba, count, data, bytes);
        if (error == A05_ARGUMENT) return result(0, 7, 0x27);
        if (error || (c[0] != 0x0a && (c[1] & 8U) && A05Flush(card))) return result(0, 3, 0x0c);
        return result(bytes, 0, 0);
    }
    case 0x04: case 0x15: case 0x2e: case 0x41: case 0x42:
    case 0x48: case 0x55: case 0x89: case 0x8e: case 0x93: case 0xae:
#else
    case 0x04: case 0x0a: case 0x15: case 0x2a: case 0x2e: case 0x41: case 0x42:
    case 0x48: case 0x55: case 0x89: case 0x8a: case 0x8e: case 0x93: case 0xaa: case 0xae:
#endif
        return result(0, 7, 0x27); // Data protect
    default:
        return result(0, 5, 0x20); // Unsupported opcode
    }
    if (n > allocation) n = allocation;
    if (n > bytes) n = bytes;
    if (n && (!dataIn || !data)) return invalid;
    for (A05_U32 i = 0; i < n; ++i) data[i] = reply[i];
    return result(n, 0, 0);
}
