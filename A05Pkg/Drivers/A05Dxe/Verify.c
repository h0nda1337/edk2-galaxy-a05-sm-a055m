// A05P10. Qualify the exact transfer sizes and LBAs with an independent
// PIO copy before calling the three-round timer. No card write path.
#include "ReadTest.h"
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/TimerLib.h>
#ifdef A05_MSDC_SYSTEM
#include <Library/CacheMaintenanceLib.h>
#define SEQ_CRC  0xCDF9AB85U
#define RND_CRC  0xD9C49855U
#else
#define SEQ_CRC  0xC2C13FE2U
#define RND_CRC  0x5EB6AE1FU
#endif

#define LINEAR_BYTES  SIZE_16MB
#define PROBE_BYTES   (LINEAR_BYTES + SIZE_1MB)

STATIC UINT8  *Snapshot;

STATIC_ASSERT (WINDOW_SECTORS * SECTOR_BYTES == 65536 * SIZE_4KB, "Unexpected random span");
STATIC_ASSERT (PROBE_BYTES == 128 * SIZE_128KB + 256 * SIZE_4KB, "Unexpected PIO plan");

STATIC
BOOLEAN
CheckRow (
  IN OUT A05_CARD           *Card,
  IN EFI_BLOCK_IO_PROTOCOL  *Window,
  IN UINT8                  *Buffer,
  IN UINT32                 Size,
  IN UINT64                 Begin
  )
{
  UINT32  Page;
  UINT32  Index;
  UINT32  Count;
  UINT32  Offset;
  UINT8   *Expected;
  UINT8   *Target;
  BOOLEAN Random;

  Random = Size == SIZE_4KB;
  Count  = Random ? 256 : LINEAR_BYTES / Size;
  Page   = 8191;
  for (Index = 0; Index < Count; Index++) {
    if (GetPerformanceCounter () - Begin >= 6 * Card->Frequency) {
      Card->Failure = "CHECK LIMIT";
      return FALSE;
    }

    if (Random) {
      Page     = (Page * 1664525U + 1013904223U) & 0xFFFFU;
      Offset   = Page * SIZE_4KB;
      Expected = Snapshot + LINEAR_BYTES + Index * SIZE_4KB;
    } else {
      Offset   = Index * Size;
      Expected = Snapshot + Offset;
    }

    // Only PIO populates Snapshot. DMA must always use the guarded buffer
    // accepted by A05DmaPrepare, including both halves of a 1 MiB read.
    Target = Card->Fast ? Buffer : Expected;
    if (EFI_ERROR (Window->ReadBlocks (Window, Window->Media->MediaId,
                                      Offset / SECTOR_BYTES, Size, Target))) {
      return FALSE;
    }
    if (Card->Fast && (CompareMem (Buffer, Expected, Size) != 0)) {
      Card->Failure = Random ? "DATA 4K" : (Size == SIZE_1MB ? "DATA 1M" : "DATA 128K");
      return FALSE;
    }
  }

  return TRUE;
}

BOOLEAN
A05CheckPayload (
  IN OUT A05_CARD           *Card,
  IN EFI_BLOCK_IO_PROTOCOL  *Window,
  IN UINT8                  *Buffer,
  IN CONST UINT8            *Reference
  )
{
  UINT64  Begin;

  if (!Card->Open || !Card->Verified || Card->Quarantine || (Card->Failure != NULL) ||
      (Card->Fast != (Snapshot != NULL))) {
    Card->Failure = "CHECK STATE";
    return FALSE;
  }
  Begin = GetPerformanceCounter ();
  if (!Card->Fast) {
    A05Show (1, "PIO REFERENCE 17 MIB");
    Snapshot = AllocatePages (EFI_SIZE_TO_PAGES (PROBE_BYTES));
    if (Snapshot == NULL) {
      Card->Failure = "CHECK MEMORY";
      return FALSE;
    }
    // The 1 MiB and 128 KiB rows cover exactly the same first 16 MiB.
    if (!CheckRow (Card, Window, Buffer, SIZE_128KB, Begin) ||
        !CheckRow (Card, Window, Buffer, SIZE_4KB, Begin)) {
      return FALSE;
    }
    if (CompareMem (Reference, Snapshot, SIZE_4KB) != 0) {
      Card->Failure = "PIO MISMATCH";
      return FALSE;
    }
#ifdef A05_MSDC_CRC
    // The two independent expected CRCs cover the exact raw sample of
    // A055MUBUGDZB2, including page order and overlap. Never use these
    // checksums as a substitute for image authentication.
    A05Show (1, "CHECK FACTORY SAMPLE");
    if (CalculateCrc32 (Snapshot, LINEAR_BYTES) != SEQ_CRC) {
      Card->Failure = "FACTORY SEQ CRC";
      return FALSE;
    }
    if (CalculateCrc32 (Snapshot + LINEAR_BYTES, SIZE_1MB) != RND_CRC) {
      Card->Failure = "FACTORY RND CRC";
      return FALSE;
    }
#endif
    return TRUE;
  }

  A05Show (1, "CHECK DMA 33 MIB");
  return CheckRow (Card, Window, Buffer, SIZE_1MB, Begin) &&
         CheckRow (Card, Window, Buffer, SIZE_128KB, Begin) &&
         CheckRow (Card, Window, Buffer, SIZE_4KB, Begin);
}

#ifdef A05_MSDC_SYSTEM
// Only the fixed A05P12 plan can enter this path. Prepare before starting
// a row, and compare the entire row after its last timestamp. The two
// sequential rows read identical data so stale contents are dangerous.
BOOLEAN
A05StageRow (
  IN OUT A05_CARD  *Card,
  IN OUT UINT8     *Buffer,
  IN UINT32        Size,
  IN UINT32        Count,
  IN BOOLEAN       Begin
  )
{
  CONST UINT64  *Expected;
  UINT64        *Target;
  UINTN         Words;
  UINTN         I;

  if (!Card->Fast || !Card->Verified || Card->Quarantine || (Card->Failure != NULL) ||
      (Card->Staging == Begin) || (Buffer == NULL) || (((UINTN)Buffer & EFI_PAGE_MASK) != 0) ||
      (Snapshot == NULL) ||
      !(((Size == SIZE_1MB) && (Count == 16)) ||
        ((Size == SIZE_128KB) && (Count == 128)) ||
        ((Size == SIZE_4KB) && (Count == 256)))) {
    Card->Failure = "STAGE STATE";
    return FALSE;
  }

  Target   = (UINT64 *)Buffer;
  Expected = (CONST UINT64 *)(Snapshot + ((Size == SIZE_4KB) ? LINEAR_BYTES : 0));
  Words    = Size * Count / sizeof (*Target);
  if (Begin) {
    for (I = 0; I < Words; I++) {
      Target[I] = ~Expected[I];
    }
    WriteBackInvalidateDataCacheRange (Target, Size * Count);
    Card->Staging = TRUE;
    return TRUE;
  }

  Card->Staging = FALSE;
  if (CompareMem (Target, Expected, Size * Count) != 0) {
    Card->Failure = (Size == SIZE_4KB) ? "TIMED 4K" : (Size == SIZE_128KB) ? "TIMED 128K" : "TIMED 1M";
    return FALSE;
  }
  return TRUE;
}
#endif

#ifdef A05_MSDC_REOPEN
CONST UINT8 *
A05ReopenReference (
  VOID
  )
{
  return Snapshot;
}
#endif

VOID
A05ReleasePayload (
  VOID
  )
{
  if (Snapshot != NULL) {
    ZeroMem (Snapshot, PROBE_BYTES);
    FreePages (Snapshot, EFI_SIZE_TO_PAGES (PROBE_BYTES));
    Snapshot = NULL;
  }
}
