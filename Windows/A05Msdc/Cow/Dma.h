// Optional read-only descriptor engine for LABM0002 on the DMA emulator.
// One contiguous low guest allocation, never a SCSI request's data buffer.
#ifndef A05_VIRTUAL_DMA_H
#define A05_VIRTUAL_DMA_H
#if !defined(A05_LAB_COW) || !defined(A05_LAB_DMA) || !defined(A05_LAB_TIMING)
#error The DMA exercise requires the timed virtual overlay
#endif

#define A05_DMA_WINDOW  (8192U + A05_MAX_BYTES + 4096U)
#define A05_DMA_LOW     0x40000000U
#define A05_DMA_LAST    0xffffffffU
#define A05_DMA_ADDRESS_OK(x) \
    ((x) >= A05_DMA_LOW && (x) <= A05_DMA_LAST - A05_DMA_WINDOW + 1U && !((x) & 4095U))

typedef struct {
    volatile A05_U32 *memory;
    A05_U32 bus;
    A05_U32 held;
} A05_DMA_ARENA;

A05_DMA_ARENA *A05DmaArena(void *context);

#endif
