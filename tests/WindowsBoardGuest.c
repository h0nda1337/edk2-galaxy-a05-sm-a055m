// Private synthetic UEFI guest for run_windows_board.py. No Windows code.
// The runner places it only on its temporary FAT volume, never on a device.
#ifndef A05_SYNTHETIC_VM
#error Use the virtual board test runner
#endif
#include <Uefi.h>
#include "Msdc.h"

static A05_CARD owner, probe;
static A05_U8 data[A05_MAX_BYTES];
static UINT64 map[16384];

void *memset(void *p, int v, __SIZE_TYPE__ n)
{
    volatile A05_U8 *b = p;
    while (n--) *b++ = (A05_U8)v;
    return p;
}

static A05_U32 reg(void *ignored, A05_U32 off)
{
    (void)ignored;
    return *(volatile A05_U32 *)(UINTN)(A05_LAB_BASE + off);
}

static void out(void *ignored, A05_U32 off, A05_U32 v)
{
    (void)ignored;
    *(volatile A05_U32 *)(UINTN)(A05_LAB_BASE + off) = v;
    __asm__ volatile("dsb sy" ::: "memory");
}

static int ticks(void *ignored, A05_U64 *now)
{
    (void)ignored;
    __asm__ volatile("isb\nmrs %0, cntvct_el0" : "=r" (*now));
    return 1;
}

static void init(A05_CARD *c)
{
    c->read = reg;
    c->write = out;
    c->time = ticks;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r" (c->frequency));
}

static void report(const char *s)
{
    volatile UINT32 *serial = (volatile UINT32 *)(UINTN)0x09000000;
    while (*s) *serial = *s++;
    *serial = '\n';
}

static A05_RESULT transfer(int write, A05_U32 lba, A05_U32 blocks)
{
    A05_U8 request[] = {write ? 0x2a : 0x28, write ? 8 : 0,
                        lba >> 24, lba >> 16, lba >> 8, lba,
                        0, blocks >> 8, blocks, 0};
    return A05Scsi(&owner, request, 10, !write, data, blocks * 512);
}

#define TEST(p) do { if (!(p)) return __LINE__; } while (0)
#ifdef A05_LAB_DMA
#include "WindowsDmaGuest.inc"
#endif

static unsigned run(EFI_HANDLE image, EFI_BOOT_SERVICES *bs)
{
    UINTN size = sizeof(map), key, stride;
    UINT32 version;
    A05_U32 commands = reg(0, 0xe0);
    init(&probe);
    TEST(probe.frequency == 13000000 && commands > 6 && !reg(0, 0xf0));
    TEST(A05Open(&probe) == A05_DEVICE && !probe.ready && reg(0, 0xe0) == commands);
    report("SYNTHETIC EFI OWNER REFUSED");
#ifdef A05_LAB_DMA
    TEST(!dmaPages(bs));
#endif
    TEST(bs->GetMemoryMap(&size, (EFI_MEMORY_DESCRIPTOR *)map, &key, &stride, &version) == EFI_SUCCESS);
    TEST(bs->ExitBootServices(image, key) == EFI_SUCCESS);
    __asm__ volatile("msr daifset, #0xf\nisb" ::: "memory");

    // Only the real firmware callback may switch the virtual endpoint.
    TEST(reg(0, A05_LAB_ID) == A05_LAB_TAG && !reg(0, 0xe0) && !reg(0, 0xf0));
    init(&owner);
    enum A05_ERROR rc = A05Open(&owner);
    out(0, 0xd8, 0x03000000U | rc);
#ifndef A05_LAB_COW
    if (rc == A05_EVENT) {
        commands = reg(0, 0xe0);
        TEST(!owner.ready && owner.fault == rc && A05Open(&owner) == rc);
        TEST(transfer(0, 128, 128).key == 2 && transfer(1, 128, 128).key == 2);
        TEST(reg(0, 0xe0) == commands);
        report("SYNTHETIC CRC STOP");
        return 0;
    }
#endif
    TEST(rc == A05_OK && owner.ready && reg(0, 0xe0) == 6 && reg(0, 0xec) == 67 * 512);
#if defined(A05_LAB_DMA) && A05_DMA_FAULT
    return dmaNegative();
#endif
    TEST(transfer(0, 128, 128).bytes == sizeof(data));
    for (UINTN i = 0; i < sizeof(data); i++) TEST(data[i] == (A05_U8)(i * 13 + 17));
    TEST(transfer(0, 2048, 1).bytes == 512 && data[510] == 0x55 && data[511] == 0xaa);
    TEST(transfer(0, A05_SECTORS - 1, 2).asc == 0x21);
    TEST(transfer(1, 0, 1).key == 7 && transfer(1, 534528, 1).key == 7);
    TEST(reg(0, 0xe0) == 8);
#ifdef A05_LAB_COW
    TEST(transfer(0, 567296, 1).bytes == 512 && data[3] == 'N' && data[4] == 'T');
    TEST(transfer(1, 50898943, 2).key == 7 && reg(0, 0xe0) == 9);
    for (UINTN i = 0; i < sizeof(data); i++) data[i] = (A05_U8)(i * 29 + 23);
    TEST(transfer(1, 601088, 128).bytes == sizeof(data) && A05Flush(&owner) == A05_OK);
    memset(data, 0, sizeof(data));
    TEST(transfer(0, 601088, 128).bytes == sizeof(data));
    for (UINTN i = 0; i < sizeof(data); i++) TEST(data[i] == (A05_U8)(i * 29 + 23));
    TEST(reg(0, 0xe0) == 11);
    report("SYNTHETIC OVERLAY READBACK");
#else
    TEST(transfer(1, 2048, 128).key == 7 && reg(0, 0xe0) == 8);
    report("SYNTHETIC WRITE PROTECTED");
#endif
    TEST(!reg(0, 0xf0) && !reg(0, 0x0c));
    out(0, 0xd8, 0x54455354U);
    return 0;
}

EFI_STATUS EFIAPI EfiMain(EFI_HANDLE image, EFI_SYSTEM_TABLE *st)
{
#ifdef A05_LAB_COW
    const UINT32 tag = 0x41303557U;
#else
    const UINT32 tag = 0x41303556U;
#endif
    if (!st || !st->BootServices || reg(0, A05_LAB_ID) != tag) return EFI_UNSUPPORTED;
    unsigned line = run(image, st->BootServices);
    if (line) {
        char msg[] = "SYNTHETIC FAIL 0000";
        for (unsigned i = 0; i < 4; i++, line /= 10)
            msg[sizeof(msg) - 2 - i] += line % 10;
        report(msg);
    } else report("SYNTHETIC PASS");
    for (;;) __asm__ volatile("wfi");
}
