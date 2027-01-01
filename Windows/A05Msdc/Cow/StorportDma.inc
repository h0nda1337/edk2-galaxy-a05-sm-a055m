// Private allocation for the QEMU ARM64 virtual adapter. Called at discovery
// and on resource release, never per SRB. The hardware fixture is synchronous.
A05_DMA_ARENA *A05DmaArena(void *context)
{
    ADAPTER *a = context;
    return &a->arena;
}

static void freeArena(ADAPTER *a)
{
    A05_DMA_ARENA *d = &a->arena;
    if (!d->memory || d->held) return;
    if (StorPortFreeContiguousMemorySpecifyCache(a, (PVOID)d->memory,
                                                A05_DMA_WINDOW, MmNonCached) == STOR_STATUS_SUCCESS) {
        d->memory = NULL;
        d->bus = 0;
    }
}

static int mapArena(ADAPTER *a)
{
    A05_DMA_ARENA *d = &a->arena;
    PHYSICAL_ADDRESS min, max, boundary;
    PVOID memory = NULL;
    min.QuadPart = A05_DMA_LOW;
    max.QuadPart = A05_DMA_LAST;
    boundary.QuadPart = 0;
    if (d->memory || d->held || d->bus || a->active || a->stopped) return 0;
    if (StorPortAllocateContiguousMemorySpecifyCacheNode(
            a, A05_DMA_WINDOW, min, max, boundary, MmNonCached, MM_ANY_NODE_OK,
            &memory) != STOR_STATUS_SUCCESS || !memory) return 0;
    d->memory = memory;
    if ((ULONG_PTR)memory & 4095U) return 0;
    // For this allocator the returned Length is not a contiguity guarantee.
    // Check the device address of each page and the last byte independently.
    for (ULONG i = 0; ; i += 4096U) {
        ULONG unused = 0;
        ULONG at = i == A05_DMA_WINDOW ? A05_DMA_WINDOW - 1U : i;
        STOR_PHYSICAL_ADDRESS p = StorPortGetPhysicalAddress(a, NULL, (PUCHAR)memory + at, &unused);
        if (!i) {
            if (!A05_DMA_ADDRESS_OK(p.QuadPart)) return 0;
            d->bus = (A05_U32)p.QuadPart;
        }
        if ((A05_U64)p.QuadPart != (A05_U64)d->bus + at) return 0;
        if (i == A05_DMA_WINDOW) return 1;
    }
}
