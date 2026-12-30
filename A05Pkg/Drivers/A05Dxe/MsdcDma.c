// Experimental MSDC0 descriptor DMA. The command path stays in Msdc.c.
// DMA sees one page containing fixed-format descriptors and a single
// preallocated receive buffer, never an arbitrary EFI caller's address.
#include <PiDxe.h>
#include <Library/ArmLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/CacheMaintenanceLib.h>
#include <Library/HobLib.h>
#include <Library/IoLib.h>
#include <Library/TimerLib.h>
#include "Msdc.h"

#define MAX_REQUEST      SIZE_512KB
#define SEGMENT          SIZE_32KB
#define DESC_CONTROL     (BIT8 | (6U << 12))
#define DESC_ENABLE      BIT1
#define ENGINE_ACTIVE    BIT0
#define DMA_START        BIT0
#define DMA_STOP         BIT1
#define GUARD_BYTES      SIZE_4KB
#define DMA_FAILURE      (CRC_ERRORS | TIMEOUTS | HOST_ERRORS)
#define START_TAG        0x9BCA711F21899452ULL
#define END_TAG          0x64358EE0DE766BADULL

typedef struct {
  UINT32  Flags;
  UINT32  Next;
  UINT32  Pointer;
  UINT32  Length;
} BUFFER_DESCRIPTOR;

typedef struct {
  BUFFER_DESCRIPTOR  Transfer;
  UINT32             Reserved[3];
} GENERAL_DESCRIPTOR;

typedef struct {
  GENERAL_DESCRIPTOR  Head;
  GENERAL_DESCRIPTOR  End;
  UINT32              Pad[2];
  BUFFER_DESCRIPTOR   Segment[MAX_REQUEST / SEGMENT];
} DESCRIPTORS;

STATIC_ASSERT (sizeof (GENERAL_DESCRIPTOR) == 28, "Unexpected GPD spacing");
STATIC_ASSERT (sizeof (BUFFER_DESCRIPTOR) == 16, "Unexpected BD spacing");
STATIC_ASSERT (OFFSET_OF (DESCRIPTORS, Segment) == 64, "Unexpected segment alignment");
STATIC_ASSERT (sizeof (DESCRIPTORS) <= EFI_PAGE_SIZE, "Descriptor page overflow");
STATIC_ASSERT (MAX_REQUEST % SEGMENT == 0 && SEGMENT < BIT16, "Invalid descriptor length");

STATIC DESCRIPTORS  *List;
STATIC UINT8        *Receive;
STATIC UINT32       SavedAddress;
STATIC UINT32       SavedControl;
STATIC UINT32       SavedStatus;

STATIC
BOOLEAN
Fail (
  IN OUT A05_CARD     *Card,
  IN CONST CHAR8      *Reason
  )
{
  Card->Failure = Reason;
  return FALSE;
}

#ifdef A05_MSDC_VERIFY
// Templates are CPU-only. All pointers in them refer to the single
// qualified list page and receive buffer, never to the templates.
#ifdef A05_MSDC_SYSTEM
// Every timed DMA target has a fixed descriptor image. The reference
// reads and the untimed replay reuse the first slot for each size.
#define SMALL_SLOTS   (SIZE_1MB / SIZE_4KB)
#define MEDIUM_SLOTS  (RECEIVE_BYTES / SIZE_128KB)
#define LARGE_SLOTS   (RECEIVE_BYTES / MAX_REQUEST)
STATIC DESCRIPTORS  Templates[SMALL_SLOTS + MEDIUM_SLOTS + LARGE_SLOTS];
#else
STATIC DESCRIPTORS  Templates[4];
#endif

STATIC
VOID
PrepareTemplates (
  VOID
  );

STATIC inline __attribute__((always_inline))
VOID
InvalidateFour (
  IN UINTN  Line
  )
{
  __asm__ __volatile__ (
    "dc ivac, %0\n\t"
    "dc ivac, %1\n\t"
    "dc ivac, %2\n\t"
    "dc ivac, %3"
    :
    : "r" (Line), "r" (Line + 64), "r" (Line + 128), "r" (Line + 192)
    : "memory"
    );
}

STATIC
VOID
InvalidatePayload (
  IN VOID    *Buffer,
  IN UINT32  Bytes
  )
{
  UINTN  Line;
  UINTN  End;

  // Only complete, exclusively owned lines after the DMA stop barrier.
  // Keep the platform library for any other CTR_EL0 geometry or alignment.
  Line = (UINTN)Buffer;
  if ((ArmDataCacheLineLength () != 64) || ((Line & 63) != 0) ||
      (Bytes == 0) || ((Bytes & 255) != 0)) {
    InvalidateDataCacheRange (Buffer, Bytes);
    return;
  }

  End = Line + Bytes;
#ifdef A05_MSDC_OVERLAP
  // Process sixteen lines per branch for the common KiB-aligned case.
  // A deferred interior also needs a 768-byte tail, still before the DSB.
  while (End - Line >= SIZE_1KB) {
    InvalidateFour (Line);
    InvalidateFour (Line + 256);
    InvalidateFour (Line + 512);
    InvalidateFour (Line + 768);
    Line += SIZE_1KB;
  }
  while (Line < End) {
    InvalidateFour (Line);
    Line += 256;
  }
#else
  do {
    InvalidateFour (Line);
    Line += 256;
  } while (Line < End);
#endif
  ArmDataSynchronizationBarrier ();
}
#endif

#ifdef A05_MSDC_OVERLAP
// QEMU-only experiment. Pair slots are distinct within one 1 MiB call.
// Both edge regions are checked immediately after the first DMA halt.
// The untouched middle remains exclusively owned by the first half.
#define CHECK_EDGE  128U

STATIC
BOOLEAN
CanPair (
  IN CONST A05_CARD  *Card,
  IN UINT32          Bytes
  )
{
  return Card->Staging && (Bytes == MAX_REQUEST) && (ArmDataCacheLineLength () == 64);
}

VOID
A05FinishPair (
  IN OUT A05_CARD  *Card
  )
{
  if ((Card->PreviousHalf != NULL) && !Card->Quarantine) {
    InvalidatePayload (Card->PreviousHalf + CHECK_EDGE, MAX_REQUEST - 2 * CHECK_EDGE);
    Card->PreviousHalf = NULL;
  }
}
#endif

STATIC
BOOLEAN
Guards (
  IN UINTN  Length
  )
{
  UINT8  *Left;
  UINT8  *Right;
  UINTN  I;

  Left  = Receive - Length;
  Right = Receive + RECEIVE_BYTES;
  InvalidateDataCacheRange (Left, Length);
  InvalidateDataCacheRange (Right, Length);
#ifdef A05_MSDC_OVERLAP
  // The arena starts on a page boundary. Both checked sizes (128 bytes
  // per transfer, 4096 at close) cover complete, aligned 64-bit words.
  if ((((UINTN)Left | (UINTN)Right | Length) & 7) != 0) {
    return FALSE;
  }
  for (I = 0; I < Length / sizeof (UINT64); I++) {
    if ((((CONST UINT64 *)Left)[I] != 0xA5A5A5A5A5A5A5A5ULL) ||
        (((CONST UINT64 *)Right)[I] != 0x5A5A5A5A5A5A5A5AULL)) {
      return FALSE;
    }
  }
#else
  for (I = 0; I < Length; I++) {
    if ((Left[I] != 0xA5) || (Right[I] != 0x5A)) {
      return FALSE;
    }
  }
#endif
  return TRUE;
}

BOOLEAN
A05DmaOpen (
  IN OUT A05_CARD  *Card,
  IN UINT8         *Allocation
  )
{
  CONST EFI_HOB_HANDOFF_INFO_TABLE  *Hob;
  UINTN                             Base;
  UINT32                            Config;

  Base = (UINTN)Allocation;
  Hob  = GetHobList ();
  // SEC publishes only its private, identity-mapped 64 MiB low pool on
  // this profile. Require the entire allocation to lie inside that pool.
  if (!Card->Open || !Card->Verified || Card->Fast || Card->Quarantine ||
      (Card->Failure != NULL) || (Hob == NULL) ||
      (Hob->Header.HobType != EFI_HOB_TYPE_HANDOFF) ||
      (Hob->EfiMemoryBottom < 0x4E000000ULL) || (Hob->EfiMemoryTop > 0x6E000000ULL) ||
      (Hob->EfiMemoryTop <= Hob->EfiMemoryBottom) ||
      (Hob->EfiMemoryTop - Hob->EfiMemoryBottom != SIZE_64MB) ||
      ((Base & EFI_PAGE_MASK) != 0) || (Base < Hob->EfiMemoryBottom) ||
      (Base > Hob->EfiMemoryTop - TEST_BYTES)) {
    return Fail (Card, "DMA MEMORY");
  }

  Config       = MmioRead32 (CFG);
  SavedControl = MmioRead32 (DMA_CONTROL);
  SavedStatus  = MmioRead32 (DMA_STATUS);
  SavedAddress = MmioRead32 (DMA_ADDRESS);
  if ((Config != (ACTIVE_CONFIG (Card) | PIO)) || ((SavedControl & 7) != 0) ||
      ((SavedStatus & ENGINE_ACTIVE) != 0) || ((MmioRead32 (DMA_HIGH) & 15) != 0) ||
      ((MmioRead32 (BUSY) & 3) != 0) || ((MmioRead32 (FIFOCS) & 0x80FF00FFU) != 0) ||
      ((MmioRead32 (EVENTS) & (TRANSFER | DMA_FAILURE)) != 0)) {
    return Fail (Card, "DMA HOST");
  }

  List    = (DESCRIPTORS *)Allocation;
  Receive = Allocation + DATA_OFFSET;
  ZeroMem (List, SIZE_4KB);
#ifdef A05_MSDC_VERIFY
  PrepareTemplates ();
#endif
  SetMem (Receive - GUARD_BYTES, GUARD_BYTES, 0xA5);
  SetMem (Receive + RECEIVE_BYTES, GUARD_BYTES, 0x5A);
  SetMem (Receive, RECEIVE_BYTES, 0xC3);
  // No CPU stores during a DMA transaction. The PIO reference page
  // at the very end has separate cache lines and never enters a descriptor.
  WriteBackInvalidateDataCacheRange (Allocation, TEST_BYTES - SIZE_4KB);
  Card->Fast = TRUE;
  MmioWrite32 (CFG, Config & ~PIO);
  MmioWrite32 (DMA_STATUS, SavedStatus | DESC_ENABLE);
  MmioWrite32 (DMA_CONTROL, DESC_CONTROL);
  if (((MmioRead32 (CFG) & PIO) != 0) ||
      ((MmioRead32 (DMA_STATUS) & (DESC_ENABLE | ENGINE_ACTIVE)) != DESC_ENABLE) ||
      ((MmioRead32 (DMA_CONTROL) & 0x7507U) != DESC_CONTROL)) {
    return Fail (Card, "DMA SETUP");
  }
  return TRUE;
}

STATIC
VOID
Describe (
  OUT BUFFER_DESCRIPTOR  *Entry,
  IN UINT32              Flags,
  IN UINTN               Next,
  IN UINTN               Pointer,
  IN UINT32              Bytes
  )
{
  UINT8  Sum;
  UINTN  I;

  Entry->Flags   = Flags;
  Entry->Next    = (UINT32)Next;
  Entry->Pointer = (UINT32)Pointer;
  Entry->Length  = Bytes;
  Sum = 0;
  for (I = 0; I < sizeof (*Entry); I++) {
    Sum = (UINT8)(Sum + ((UINT8 *)Entry)[I]);
  }
  Entry->Flags |= (UINT32)(0xFF - Sum) << 8;
}

STATIC
VOID
FillList (
  OUT DESCRIPTORS  *Image,
  IN VOID          *Buffer,
  IN UINT32        Bytes
  )
{
  UINT32  Offset;
  UINT32  Size;
  UINTN   Next;
  UINTN   Index;

  ZeroMem (Image, sizeof (*Image));
  // An unowned second general descriptor terminates the queue.
  Describe (&Image->Head.Transfer, BIT0 | BIT1, (UINTN)&List->End, (UINTN)List->Segment, 0);
  for (Index = 0, Offset = 0; Offset < Bytes; Index++, Offset += Size) {
    Size = MIN (SEGMENT, Bytes - Offset);
    Next = (Offset + Size == Bytes) ? 0 : (UINTN)&List->Segment[Index + 1];
    Describe (&Image->Segment[Index], (Next == 0) ? BIT0 : 0, Next, (UINTN)Buffer + Offset, Size);
  }
}

#ifdef A05_MSDC_VERIFY
STATIC
VOID
PrepareTemplates (
  VOID
  )
{
#ifdef A05_MSDC_SYSTEM
  UINTN  I;

  for (I = 0; I < SMALL_SLOTS; I++) {
    FillList (&Templates[I], Receive + I * SIZE_4KB, SIZE_4KB);
  }
  for (I = 0; I < MEDIUM_SLOTS; I++) {
    FillList (&Templates[SMALL_SLOTS + I], Receive + I * SIZE_128KB, SIZE_128KB);
  }
  for (I = 0; I < LARGE_SLOTS; I++) {
    FillList (&Templates[SMALL_SLOTS + MEDIUM_SLOTS + I], Receive + I * MAX_REQUEST, MAX_REQUEST);
  }
#else
  FillList (&Templates[0], Receive, SIZE_4KB);
  FillList (&Templates[1], Receive, SIZE_128KB);
  FillList (&Templates[2], Receive, MAX_REQUEST);
  FillList (&Templates[3], Receive + MAX_REQUEST, MAX_REQUEST);
#endif
}
#endif

BOOLEAN
A05DmaPrepare (
  IN OUT A05_CARD  *Card,
  IN VOID          *Buffer,
  IN UINT32        Bytes
  )
{
#ifdef A05_MSDC_SYSTEM
  UINTN  Offset;
#endif
#ifdef A05_MSDC_VERIFY
  UINTN  Index;
#endif

  if (!Card->Fast || Card->Quarantine || !Card->Verified ||
      ((Bytes != SIZE_4KB) && (Bytes != SIZE_128KB) && (Bytes != MAX_REQUEST)) ||
#ifdef A05_MSDC_SYSTEM
      (!Card->Staging &&
       (Buffer != Receive) && ((Bytes != MAX_REQUEST) || (Buffer != Receive + MAX_REQUEST))) ||
#else
      ((Buffer != Receive) && ((Bytes != MAX_REQUEST) || (Buffer != Receive + MAX_REQUEST))) ||
#endif
      ((MmioRead32 (DMA_STATUS) & (ENGINE_ACTIVE | DESC_ENABLE)) != DESC_ENABLE) ||
      ((MmioRead32 (DMA_CONTROL) & 0x7507U) != DESC_CONTROL) ||
      ((MmioRead32 (DMA_HIGH) & 15) != 0)) {
    return Fail (Card, "DMA RANGE");
  }

#ifdef A05_MSDC_VERIFY
#ifdef A05_MSDC_SYSTEM
  Offset = (UINTN)Buffer - (UINTN)Receive;
  if (((UINTN)Buffer < (UINTN)Receive) || (Offset > RECEIVE_BYTES - Bytes) ||
      ((Offset & (Bytes - 1)) != 0) || ((Bytes == SIZE_4KB) && (Offset >= SIZE_1MB))) {
    return Fail (Card, "DMA SLOT");
  }
#ifdef A05_MSDC_OVERLAP
  if (CanPair (Card, Bytes) && ((Offset & MAX_REQUEST) != 0)) {
    if (Card->PreviousHalf != Receive + Offset - MAX_REQUEST) {
      return Fail (Card, "DMA PAIR");
    }
  } else if (Card->PreviousHalf != NULL) {
    return Fail (Card, "DMA PENDING");
  }
#endif
  Index = (Bytes == SIZE_4KB) ? Offset / SIZE_4KB :
          (Bytes == SIZE_128KB) ? SMALL_SLOTS + Offset / SIZE_128KB :
          SMALL_SLOTS + MEDIUM_SLOTS + Offset / MAX_REQUEST;
#else
  Index = (Bytes == SIZE_4KB) ? 0 : (Bytes == SIZE_128KB) ? 1 : (Buffer == Receive) ? 2 : 3;
#endif
  CopyMem (List, &Templates[Index], sizeof (*List));
#else
  FillList (List, Buffer, Bytes);
#endif
  WriteBackInvalidateDataCacheRange (List, sizeof (*List));
  // Reject a stale buffer or a missing tail even when DONE and HWO look
  // normal. These two sentinels are probes, not a checksum of the payload.
  *(UINT64 *)Buffer = START_TAG;
  *(UINT64 *)((UINT8 *)Buffer + Bytes - sizeof (UINT64)) = END_TAG;
  WriteBackInvalidateDataCacheRange (Buffer, sizeof (UINT64));
  WriteBackInvalidateDataCacheRange ((UINT8 *)Buffer + Bytes - sizeof (UINT64), sizeof (UINT64));
  MmioWrite32 (EVENTS, MmioRead32 (EVENTS) & DMA_EVENTS);
  MmioWrite32 (DMA_ADDRESS, (UINT32)(UINTN)List);
  if ((MmioRead32 (DMA_ADDRESS) != (UINT32)(UINTN)List) ||
      ((MmioRead32 (EVENTS) & (DMA_EVENTS | DMA_FAILURE)) != 0)) {
    return Fail (Card, "DMA ADDRESS");
  }
  return TRUE;
}

STATIC
BOOLEAN
Halt (
  IN OUT A05_CARD  *Card
  )
{
  UINT64  Start;
  UINTN   Polls;

  Start = GetPerformanceCounter ();
  MmioWrite32 (DMA_CONTROL, DESC_CONTROL | DMA_STOP);
  for (Polls = 0; Polls < 500000; Polls++) {
    if (((MmioRead32 (DMA_CONTROL) & (DMA_START | DMA_STOP)) == 0) &&
        ((MmioRead32 (DMA_STATUS) & ENGINE_ACTIVE) == 0)) {
      ArmDataSynchronizationBarrier ();
      return TRUE;
    }
    if (GetPerformanceCounter () - Start >= Card->Frequency / 50) {
      break;
    }
  }
  // Never hand an allocation back to DXE if the engine may still own it.
  Card->Quarantine = TRUE;
  return Fail (Card, "DMA STOP");
}

BOOLEAN
A05DmaPull (
  IN OUT A05_CARD  *Card,
  OUT VOID         *Buffer,
  IN UINT32        Bytes,
  IN UINT64        Begin
  )
{
  UINT32  Event;
  UINTN   Polls;
  BOOLEAN Done;

  if (((MmioRead32 (DMA_STATUS) & (DESC_ENABLE | ENGINE_ACTIVE)) != DESC_ENABLE) ||
      ((MmioRead32 (DMA_HIGH) & 15) != 0) ||
      (MmioRead32 (DMA_ADDRESS) != (UINT32)(UINTN)List) ||
      ((MmioRead32 (EVENTS) & (DMA_FAILURE | DATA_OK | DMA_EVENTS)) != 0)) {
    return Fail (Card, "DMA START");
  }
  Done = FALSE;
  MmioWrite32 (DMA_CONTROL, DESC_CONTROL | DMA_START);
  for (Polls = 0; Polls < 4000000; Polls++) {
    Event = MmioRead32 (EVENTS);
#ifdef A05_MSDC_CLOCK
    Card->LastEvents = Event;
#endif
    if ((Event & DMA_FAILURE) != 0) {
      Card->Failure = (Event & TIMEOUTS) ? "DMA TIMEOUT" : "DMA ERROR";
      break;
    }
    if ((Event & DATA_OK) != 0) {
      Done = TRUE;
      break;
    }
#ifdef A05_MSDC_OVERLAP
    // Only do deferred work on the first poll without completion or error.
    // The controller has already released this disjoint previous payload.
    if ((Polls == 0) && (Card->PreviousHalf != NULL)) {
      A05FinishPair (Card);
    }
#endif
    if (GetPerformanceCounter () - Begin >= Card->Frequency / 2) {
      break;
    }
  }

  if (!Halt (Card)) {
    return FALSE;
  }
  Event = MmioRead32 (EVENTS);
  if (Card->Failure != NULL) {
    return FALSE;
  }
  if (!Done) {
    return Fail (Card, "DMA DEADLINE");
  }
  if (((Event & DMA_FAILURE) != 0) || ((Event & DATA_OK) == 0) ||
      ((MmioRead32 (FIFOCS) & 0x80FF00FFU) != 0) ||
      ((MmioRead32 (BUSY) & 3) != 0) || ((MmioRead32 (PINS) & BIT16) == 0)) {
    return Fail (Card, "DMA LATE");
  }
  MmioWrite32 (EVENTS, Event & (DMA_EVENTS | TRANSFER));
  InvalidateDataCacheRange (List, sizeof (*List));
  if ((List->Head.Transfer.Flags & BIT0) != 0) {
    return Fail (Card, "DMA OWNER");
  }
#ifdef A05_MSDC_OVERLAP
  if (CanPair (Card, Bytes) && ((((UINTN)Buffer - (UINTN)Receive) & MAX_REQUEST) == 0)) {
    InvalidateDataCacheRange (Buffer, CHECK_EDGE);
    InvalidateDataCacheRange ((UINT8 *)Buffer + Bytes - CHECK_EDGE, CHECK_EDGE);
    Card->PreviousHalf = Buffer;
  } else {
    InvalidatePayload (Buffer, Bytes);
  }
#elif defined (A05_MSDC_VERIFY)
  InvalidatePayload (Buffer, Bytes);
#else
  InvalidateDataCacheRange (Buffer, Bytes);
#endif
  if (!Guards (128)) {
    return Fail (Card, "DMA GUARD");
  }
  if ((*(UINT64 *)Buffer == START_TAG) ||
      (*(UINT64 *)((UINT8 *)Buffer + Bytes - sizeof (UINT64)) == END_TAG)) {
    return Fail (Card, "DMA SHORT");
  }
  return TRUE;
}

VOID
A05DmaClose (
  IN OUT A05_CARD  *Card
  )
{
  if (Card->Quarantine || ((MmioRead32 (DMA_STATUS) & ENGINE_ACTIVE) != 0) ||
      ((MmioRead32 (DMA_CONTROL) & 7) != 0)) {
    Card->Quarantine = TRUE;
    Card->Failure    = "DMA STOP";
    return;
  }
#ifdef A05_MSDC_OVERLAP
  if (Card->PreviousHalf != NULL) {
    Card->Quarantine = TRUE;
    Card->Failure    = "DMA PENDING";
    return;
  }
#endif
  if (!Guards (GUARD_BYTES)) {
    Card->Quarantine = TRUE;
    Card->Failure    = "DMA GUARD";
    return;
  }
  if ((MmioRead32 (BUSY) & 3) != 0) {
    Card->Quarantine = TRUE;
    if (Card->Failure == NULL) {
      Card->Failure = "DMA BUSY";
    }
    return;
  }
  MmioWrite32 (DMA_ADDRESS, SavedAddress);
  MmioWrite32 (DMA_CONTROL, SavedControl);
  MmioWrite32 (DMA_STATUS, SavedStatus);
#ifdef A05_MSDC_VERIFY
  // A completed transfer does not imply that the host accepted its saved
  // settings. Do not recycle a descriptor page if the engine still points
  // to it or the state of the engine is ambiguous.
  if ((MmioRead32 (DMA_ADDRESS) != SavedAddress) ||
      ((MmioRead32 (DMA_HIGH) & 15) != 0) ||
      (((MmioRead32 (DMA_CONTROL) ^ SavedControl) & 0x7507U) != 0) ||
      (((MmioRead32 (DMA_STATUS) ^ SavedStatus) & (ENGINE_ACTIVE | DESC_ENABLE)) != 0)) {
    Card->Quarantine = TRUE;
    Card->Failure    = "DMA RESTORE";
    return;
  }
#endif
  Card->Fast = FALSE;
}
