// User-space AArch64 test harness. Link the firmware's Rounds.obj and
// PrintLib. stdin supplies an exact sequence of timer and protocol calls.
// No device handles, filesystem access, or write callback.
#include "ReadTest.h"
#include <Library/TimerLib.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { BeginTest, Counter, Read, EndTest };

typedef struct {
  UINT64  Kind;
  UINT64  Arg;
  UINT64  Bytes;
  UINT64  Fault;
} EVENT;

static UINT8  Data[SIZE_1MB];
static UINT8  Reference[SIZE_4KB];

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
      (Buffer != Data) || (Ev.Fault > 2)) {
    fputs ("Unexpected read\n", stderr);
    exit (3);
  }

  if (Ev.Fault == 1) {
    return EFI_DEVICE_ERROR;
  }

  // The timing loop compares the first 4 KiB at offset zero.
  memcpy (Data, Reference, sizeof (Reference));
  if (Ev.Fault == 2) {
    Data[sizeof (Reference) - 1] ^= 1;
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
