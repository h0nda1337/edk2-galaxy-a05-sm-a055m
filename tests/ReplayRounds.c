// User-space AArch64 test harness. Link the firmware's Rounds.obj and
// PrintLib. stdin supplies an exact sequence of timer and protocol calls.
// No device handles, filesystem access, or write callback.
#include "ReadTest.h"
#include <Library/TimerLib.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { BeginTest, Counter, Read, EndTest, Prepare, Compare };

typedef struct {
  UINT64  Kind;
  UINT64  Arg;
  UINT64  Bytes;
  UINT64  Fault;
} EVENT;

static UINT8  Data[RECEIVE_BYTES];
static UINT8  Reference[SIZE_4KB];
static UINTN  Used;
static UINTN  Stride;
static UINTN  Slots;

static EVENT
Next (UINT64 Kind)
{
  EVENT  Ev;

  if ((fread (&Ev, 1, sizeof (Ev), stdin) != sizeof (Ev)) || (Ev.Kind != Kind)) {
    fputs ("Unexpected call order\n", stderr);
    exit (2);
  }

  return Ev;
}

#ifdef A05_MSDC_SYSTEM
// Record the position of both row callbacks relative to the timestamps.
// Real poison, full-byte checks and cache ops run in check_phone_storage.
BOOLEAN
A05StageRow (
  A05_CARD  *Card,
  UINT8     *Buffer,
  UINT32    Size,
  UINT32    Count,
  BOOLEAN   Begin
  )
{
  EVENT  Ev = Next (Begin ? Prepare : Compare);
  UINTN  I;

  if ((Buffer != Data) || (Size != Ev.Bytes) || (Count != Ev.Arg) ||
      (Size == 0) || (Count == 0) || (Count > sizeof (Data) / Size) ||
      (Begin == Card->Staging)) {
    fputs ("Unexpected staging operation\n", stderr);
    exit (5);
  }

  Card->Staging = Begin;
  if (Begin) {
    Stride = Size;
    Slots  = Count;
    Used   = 0;
    return TRUE;
  }

  if ((Used != Count) || (Stride != Size) || (Slots != Count)) {
    fputs ("Row incomplete\n", stderr);
    exit (6);
  }

  Stride = Slots = Used = 0;
  for (I = 0; I < Count; I++) {
    if (memcmp (Data + I * Size, Reference, sizeof (Reference)) != 0) {
      Card->Failure = (Size == SIZE_4KB) ? "TIMED 4K" : (Size == SIZE_128KB) ? "TIMED 128K" : "TIMED 1M";
      return FALSE;
    }
  }
  return TRUE;
}
#endif

UINT64
EFIAPI
GetPerformanceCounter (VOID)
{
  return Next (Counter).Arg;
}

static EFI_STATUS
EFIAPI
ReplayRead (
  EFI_BLOCK_IO_PROTOCOL  *This,
  UINT32                 MediaId,
  EFI_LBA                Lba,
  UINTN                  Bytes,
  VOID                   *Buffer
  )
{
  EVENT  Ev;

  Ev = Next (Read);
  if ((MediaId != This->Media->MediaId) || (Lba != Ev.Arg) || (Bytes != Ev.Bytes) ||
      (Lba >= WINDOW_SECTORS) || (Bytes > sizeof (Data)) || (Bytes < sizeof (Reference)) ||
      (Bytes % SECTOR_BYTES) || (Lba + Bytes / SECTOR_BYTES > WINDOW_SECTORS) ||
      ((Slots != 0) && ((Used >= Slots) || (Bytes != Stride))) ||
      (Buffer != Data + Used * Stride) || (Ev.Fault > 2)) {
    fputs ("Unexpected read\n", stderr);
    exit (3);
  }

  if (Ev.Fault == 1) {
    return EFI_DEVICE_ERROR;
  }

  if (Slots != 0) {
    Used++;
  }
  memcpy (Buffer, Reference, sizeof (Reference));
  if (Ev.Fault == 2) {
    ((UINT8 *)Buffer)[sizeof (Reference) - 1] ^= 1;
  }

  return EFI_SUCCESS;
}

VOID
A05Show (UINTN Row, CONST CHAR8 *Text)
{
  printf ("%u %s\n", (unsigned)Row, Text);
}

int
main (void)
{
  EFI_BLOCK_IO_MEDIA     Media = { .MediaId = 42, .ReadOnly = TRUE, .BlockSize = SECTOR_BYTES,
                                   .LastBlock = WINDOW_SECTORS - 1 };
  EFI_BLOCK_IO_PROTOCOL  Io = { .Media = &Media, .ReadBlocks = ReplayRead };
  EVENT                  Begin;
  size_t                 N;

  memset (Reference, 0xA5, sizeof (Reference));
  while ((N = fread (&Begin, 1, sizeof (Begin), stdin)) != 0) {
    if ((N != sizeof (Begin)) || (Begin.Kind != BeginTest)) {
      return 4;
    }

    A05_CARD Card = { .Frequency = Begin.Arg };
#ifdef A05_MSDC_PLL
    // Synthetic split-divider and maximal GPT size, unrelated to any phone.
    Card.PllWord      = 0x020F6276;
    Card.OtherDivider = 3;
    Card.HeaderBytes  = 512;
#endif
    Stride = Slots = Used = 0;
    if (A05MeasureRounds (&Card, &Io, Data, Reference)) {
      A05ReportRounds ();
    } else {
      printf ("STOP %s\n", Card.Failure ? Card.Failure : "IO");
    }

    Next (EndTest);
    puts ("END");
  }

  return ferror (stdin) || ferror (stdout);
}
