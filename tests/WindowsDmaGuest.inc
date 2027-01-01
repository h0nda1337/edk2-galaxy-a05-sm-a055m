// Only used by the private synthetic guest after the real UEFI handoff.
#if !defined(A05_SYNTHETIC_VM) || !defined(A05_DMA_FAULT) || A05_DMA_FAULT > 5
#error DMA tests require a fixed VM fault profile
#endif

static A05_DMA_ARENA window;

A05_DMA_ARENA *A05DmaArena(void *ignored)
{
    (void)ignored;
    return &window;
}

static unsigned dmaPages(EFI_BOOT_SERVICES *bs)
{
    EFI_PHYSICAL_ADDRESS start = A05_DMA_LAST;
    TEST(bs->AllocatePages(AllocateMaxAddress, EfiLoaderData,
                           A05_DMA_WINDOW / 4096, &start) == EFI_SUCCESS);
    TEST(A05_DMA_ADDRESS_OK(start));
    window.memory = (volatile A05_U32 *)(UINTN)start;
    window.bus = (A05_U32)start;
    return 0;
}

#if A05_DMA_FAULT
static unsigned dmaNegative(void)
{
    memset(data, 0x69, sizeof(data));
    A05_RESULT result = transfer(0, 128, 128);
    TEST(result.key == 3 && result.asc == 0x11 && !result.bytes);
    TEST(!owner.ready && owner.fault == (A05_DMA_FAULT == 5 ? A05_BUSY : A05_EVENT));
    TEST(window.held == (A05_DMA_FAULT == 5));
    for (UINTN i = 0; i < sizeof(data); ++i) TEST(data[i] == 0x69);
    TEST(A05Open(&owner) == owner.fault && transfer(0, 2048, 1).key == 2);
    TEST(transfer(1, 601088, 128).key == 2 && A05Flush(&owner) == A05_NOT_READY);
    TEST(reg(0, 0xe0) == 7 && reg(0, 0xf0) == 0);
    out(0, 0xd8, 0x444d4100U | A05_DMA_FAULT);
    report("SYNTHETIC DMA STOP");
    return 0;
}
#endif
