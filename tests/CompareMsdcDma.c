// Differential descriptor-format test. Call only the original image builder
// from DXE, never its MMIO, cache, host or command code.
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include "Msdc.c"
#ifndef A05_DMA_REPLAY
#error Private RAM-only comparison
#endif

#define STATIC static
#define STATIC_ASSERT _Static_assert
#define OFFSET_OF offsetof
#define VOID void
#define IN
#define OUT
typedef uint8_t UINT8;
typedef uint32_t UINT32;
typedef uintptr_t UINTN;
#define SIZE_512KB 524288U
#define SIZE_32KB 32768U
#define EFI_PAGE_SIZE 4096U
#define BIT16 (1U << 16)
#define BIT0 1U
#define BIT1 2U
#define ZeroMem(p,n) memset((p),0,(n))
#define MIN(a,b) ((a)<(b)?(a):(b))
#include "DxeDescriptorBuilder.inc"

typedef struct {
    DESCRIPTORS reference;
    unsigned char unused[DmaPayload - sizeof(DESCRIPTORS)];
    unsigned char payload[A05_MAX_BYTES];
} NATIVE_IMAGE;
static NATIVE_IMAGE native;
_Static_assert(offsetof(NATIVE_IMAGE, payload) == DmaPayload, "Wrong address delta");
_Alignas(4096) static A05_U32 memory[A05_DMA_WINDOW / 4];
static A05_DMA_ARENA simulated;

A05_DMA_ARENA *A05DmaArena(void *unused)
{
    (void)unused;
    return &simulated;
}

int main(void)
{
    A05_U32 expected[DmaWords];
    List = &native.reference;
    // Both builders encode the same low words. These values are compared as
    // bytes, not used as addresses by any controller or operating system.
    simulated.bus = (A05_U32)(uintptr_t)List;
    simulated.memory = memory;
    for (unsigned n = 1; n <= 128; ++n) {
        FillList(List, native.payload, n * 512);
        dmaPrepare(&simulated, n * 512, expected);
        if (memcmp(List, memory, sizeof(expected)) ||
            memcmp(List, expected, sizeof(expected))) return 1;
        for (unsigned i = sizeof(expected); i < sizeof(*List); ++i)
            if (((unsigned char *)List)[i]) return 2;
    }
    puts("DXE and Windows descriptor builders agree for 128 lengths");
    return 0;
}
