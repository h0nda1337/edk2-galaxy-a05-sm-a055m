#ifndef A05_EARLY_MEMORY_LIB_H
#define A05_EARLY_MEMORY_LIB_H

#include <Base.h>

typedef struct {
  UINT64 Base;
  UINT64 Size;
} A05_MEMORY_RANGE;

// LK can fragment the RAM map into more than 16 ranges around its reservations.
#define A05_MAX_RAM_BANKS   32
#define A05_MAX_EXCLUSIONS  128

// Only the SM-A055M LK allocation is supported. These constants alone
// never authorize access. Validate the live DTB before using the range.
#define A05_LK_FB_BASE  0x75E50000ULL
#define A05_LK_FB_SIZE  0x00FB0000ULL

typedef struct {
  A05_MEMORY_RANGE  Banks[A05_MAX_RAM_BANKS];
  A05_MEMORY_RANGE  Excluded[A05_MAX_EXCLUSIONS];
  UINTN             BankCount;
  UINTN             ExcludedCount;
} A05_MEMORY_LAYOUT;

/**
  Authorize a diagnostic surface only if the LK tag and the A05 reservation
  agree and the range is isolated from all other live allocations. Layout
  must be the unmodified result of A05ReadMemoryLayout for this same FDT.
  On failure leave Framebuffer untouched.
**/
BOOLEAN
EFIAPI
A05ReadFramebuffer (
  IN CONST VOID               *Fdt,
  IN CONST A05_MEMORY_LAYOUT  *Layout,
  OUT A05_MEMORY_RANGE        *Framebuffer
  );

RETURN_STATUS
EFIAPI
A05ReadMemoryLayout (
  IN CONST VOID              *Fdt,
  IN CONST A05_MEMORY_RANGE  *Image,
  OUT A05_MEMORY_LAYOUT      *Layout
  );

/**
  Select the highest page-aligned range that fits entirely in one RAM bank.
  Excluded ranges include the loaded firmware, DTB, initrd, and static
  reservations. The caller must resolve dynamic reservations separately.
  The selected range is returned without accessing the described memory.
**/
RETURN_STATUS
EFIAPI
A05SelectEarlyMemory (
  IN CONST A05_MEMORY_RANGE  *Banks,
  IN UINTN                   BankCount,
  IN CONST A05_MEMORY_RANGE  *Excluded OPTIONAL,
  IN UINTN                   ExcludedCount,
  IN UINT64                  Size,
  OUT A05_MEMORY_RANGE       *Selected
  );

/**
  Select scratch RAM from the DTB passed in the Linux AARCH64 handoff.
  The loader must have made the DTB readable at its physical address.
  Dynamic reusable pools can be allocated later by the OS.
**/
RETURN_STATUS
EFIAPI
A05SelectEarlyMemoryFromFdt (
  IN CONST VOID              *Fdt,
  IN CONST A05_MEMORY_RANGE  *Image,
  IN UINT64                   Size,
  OUT A05_MEMORY_RANGE       *Selected
  );

#endif
