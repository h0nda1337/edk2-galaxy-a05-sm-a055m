// P18. Diagnostics for the two table sizes observed on this device.
// A match to a shorter prefix or a padded image is never a pass.
#include "Rescan.h"
#ifdef A05_QEMU_CROSSCHECK
#include "Crosscheck.h"
#endif
#include <Library/A05PioReader.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/PrintLib.h>
#include <Uefi/UefiGpt.h>

#if !defined (A05_MSDC_RESCAN) || !defined (A05_MSDC_TAIL) || defined (A05_LAB_COW)
#error This profile requires the read-only tail verifier.
#endif

#define STRIDE  128U
#define TABLE   SIZE_16KB
STATIC_ASSERT (4 * TABLE == A05_MAX_BYTES, "Unexpected scratch size");
STATIC_ASSERT (32 * SECTOR_BYTES == TABLE, "Unexpected sector size");
STATIC_ASSERT (sizeof (EFI_PARTITION_ENTRY) == STRIDE, "Unexpected GPT stride");

typedef struct {
  UINT32   Count;
  UINT32   Fields;
  UINT32   Checks;
  UINT32   Multi;
  UINT32   Single;
  UINT32   FirstMulti;
  UINT32   FirstSingle;
  UINT32   Zero;
  UINT32   Erased;
  UINT32   Nonzero;
  UINT32   Begin;
  UINT32   End;
  UINT32   Used;
  UINT32   Exact;
  UINT32   Ranges;
  UINT32   Anchors;
  UINT32   Offset;
  UINT32   Hypotheses;
  BOOLEAN  CrossChecked;
  BOOLEAN  Equal;
  BOOLEAN  Confirmed;
#ifdef A05_QEMU_CROSSCHECK
  BOOLEAN  DmaValid;
#endif
} SCAN_STATUS;

STATIC SCAN_STATUS  Scan;

// Independent bit-at-a-time IEEE CRC-32. EDK II remains the first check.
STATIC
UINT32
SlowCrc (
  IN CONST UINT8  *Data,
  IN UINTN        Bytes
  )
{
  UINT32  Value;
  UINT32  Bit;

  Value = MAX_UINT32;
  while (Bytes-- != 0) {
    Value ^= *Data++;
    for (Bit = 0; Bit < 8; Bit++) {
      Value = (Value >> 1) ^ ((Value & 1) ? 0xEDB88320U : 0);
    }
  }
  return ~Value;
}

BOOLEAN
A05RescanBegin (
  IN CONST UINT8  *Primary,
  IN CONST UINT8  *Backup,
  IN UINT32       Fields
  )
{
  CONST EFI_PARTITION_TABLE_HEADER  *P;
  CONST EFI_PARTITION_TABLE_HEADER  *B;

  ZeroMem (&Scan, sizeof (Scan));
  P = (CONST EFI_PARTITION_TABLE_HEADER *)Primary;
  B = (CONST EFI_PARTITION_TABLE_HEADER *)Backup;
  if ((P->Header.HeaderSize != 512) || (P->PartitionEntryLBA != 2) ||
      ((P->NumberOfPartitionEntries != 55) && (P->NumberOfPartitionEntries != 128)) ||
      (P->SizeOfPartitionEntry != STRIDE) || (P->FirstUsableLBA != 34) ||
      (P->LastUsableLBA != A05_SECTORS - 34) || (B->Header.HeaderSize != 92) ||
      (B->PartitionEntryLBA != A05_SECTORS - 33) || (B->NumberOfPartitionEntries != 128) ||
      (Fields & ~(BIT4 | BIT5 | BIT7))) {
    return FALSE;
  }
  Scan.Count  = P->NumberOfPartitionEntries;
  Scan.Fields = Fields;
  return TRUE;
}

// Report only a bit per proposed length or fill pattern. These observations
// have no influence on the verdict. Never use a backup entry as an address.
STATIC
UINT32
Hypotheses (
  IN CONST UINT8  *P,
  IN CONST UINT8  *B,
  IN UINT32       Target,
  OUT UINT8       *Work
  )
{
  UINT32  Flags;

  Flags = 0;
  if (SlowCrc (B, 50 * STRIDE) == Target) { Flags |= BIT0; }
  if (SlowCrc (B, 55 * STRIDE) == Target) { Flags |= BIT1; }
  if (SlowCrc (B, 14 * SECTOR_BYTES) == Target) { Flags |= BIT2; }
  ZeroMem (Work, TABLE);
  if (SlowCrc (Work, TABLE) == Target) { Flags |= BIT6; }
  CopyMem (Work, P, 55 * STRIDE);
  if (SlowCrc (Work, TABLE) == Target) { Flags |= BIT3; }
  SetMem (Work, TABLE, 0xFF);
  if (SlowCrc (Work, TABLE) == Target) { Flags |= BIT7; }
  CopyMem (Work, P, 55 * STRIDE);
  if (SlowCrc (Work, TABLE) == Target) { Flags |= BIT4; }
  if (SlowCrc (P, TABLE) == Target) { Flags |= BIT5; }
  ZeroMem (Work, TABLE);
  return Flags;
}

BOOLEAN
A05RescanInspect (
  IN CONST UINT8  *Primary,
  IN CONST UINT8  *Backup,
  IN OUT UINT8    *Scratch
  )
{
  CONST UINT8  *P;
  CONST UINT8  *A;
  CONST UINT8  *B;
  UINT32       Target;
  UINT32       Crc;
  UINT32       I;
  UINT32       Bytes;
  UINT32       Pos;

  if (((Scan.Count != 55) && (Scan.Count != 128)) || Scan.CrossChecked) {
    return FALSE;
  }
  Target = ((CONST EFI_PARTITION_TABLE_HEADER *)Backup)->PartitionEntryArrayCRC32;
  P      = Primary + SECTOR_BYTES;
  Bytes  = Scan.Count * STRIDE;
  Crc    = SlowCrc (P, Bytes);
  if ((Crc != CalculateCrc32 ((VOID *)P, Bytes)) ||
      (Crc != ((CONST EFI_PARTITION_TABLE_HEADER *)Primary)->PartitionEntryArrayCRC32)) {
    return FALSE;
  }
  for (I = 0; I < 3; I++) {
    B   = Scratch + I * TABLE;
    Crc = SlowCrc (B, TABLE);
    if (Crc != CalculateCrc32 ((VOID *)B, TABLE)) {
      Scan.Checks = 0;
      return FALSE;
    }
    if (Crc == Target) {
      Scan.Checks |= 1U << I;
    }
  }
#ifdef A05_QEMU_CROSSCHECK
  B   = A05CrossEvidence ()->table;
  Crc = SlowCrc (B, TABLE);
  if (!A05CrossEvidence ()->compared || (Crc != CalculateCrc32 ((VOID *)B, TABLE))) {
    Scan.Checks = 0;
    return FALSE;
  }
  Scan.DmaValid = Crc == Target;
#endif
  Scan.CrossChecked = TRUE;
  Scan.Equal = CompareMem (P, Scratch, TABLE) == 0;
  Scan.Hypotheses = Hypotheses (P, Scratch, Target, Scratch + 3 * TABLE);
  SetMem (Scratch + 3 * TABLE, SECTOR_BYTES, 0xFF);
  for (I = 0; I < 32; I++) {
    Pos = I * SECTOR_BYTES;
    B = Scratch + Pos;
    if (CompareMem (B, B + TABLE, SECTOR_BYTES) != 0) {
      if (!Scan.Multi) { Scan.FirstMulti = I + 1; }
      Scan.Multi++;
    }
    if (CompareMem (B, B + 2 * TABLE, SECTOR_BYTES) != 0) {
      if (!Scan.Single) { Scan.FirstSingle = I + 1; }
      Scan.Single++;
    }
    if (IsZeroBuffer (B, SECTOR_BYTES)) { Scan.Zero++; }
    if (CompareMem (B, Scratch + 3 * TABLE, SECTOR_BYTES) == 0) { Scan.Erased++; }
    if (!Scan.Offset && (Bytes <= TABLE - Pos) && (CompareMem (B, P, Bytes) == 0)) {
      Scan.Offset = I + 1;
    }
  }
  ZeroMem (Scratch + 3 * TABLE, SECTOR_BYTES);
  for (I = 0; I < 128; I++) {
    A = P + I * STRIDE;
    B = Scratch + I * STRIDE;
    if (!IsZeroBuffer (B, STRIDE)) {
      if (!Scan.Nonzero) { Scan.Begin = I + 1; }
      Scan.Nonzero++;
      Scan.End = I + 1;
    }
    if ((I >= Scan.Count) || IsZeroBuffer (A, 16)) {
      continue;
    }
    Scan.Used++;
    if (CompareMem (A, B, STRIDE) == 0) { Scan.Exact++; }
    // GPT StartingLBA and EndingLBA, compared as bytes, even if malformed.
    if (CompareMem (A + 32, B + 32, 16) == 0) {
      Scan.Ranges++;
      switch (I + 1) {
        case 35: Scan.Anchors |= BIT0; break;
        case 44: Scan.Anchors |= BIT1; break;
        case 50: Scan.Anchors |= BIT2; break;
      }
    }
  }
  return TRUE;
}

VOID
A05RescanConfirmed (
  VOID
  )
{
  Scan.Confirmed = TRUE;
}

BOOLEAN
A05RescanResult (
  IN OUT A05_CARD  *Card
  )
{
#ifdef A05_QEMU_CROSSCHECK
  CONST A05_CROSS  *Cross;

  Cross = A05CrossEvidence ();
  if (!Cross->compared || (Cross->complete != 8) || Cross->failed || Cross->active) {
    Card->Failure = "CROSS STATE";
    return FALSE;
  }
#endif
  if (!Scan.CrossChecked || !Scan.Confirmed) {
    Card->Failure = "SCAN INCOMPLETE";
  } else if (Scan.Multi || Scan.Single) {
    Card->Failure = "READ VARIES";
#ifdef A05_QEMU_CROSSCHECK
  } else if (Cross->changes) {
    Card->Failure = "DMA VARIES";
  } else if (Cross->different[0] || Cross->different[1] || Cross->different[2] ||
             (Scan.DmaValid != (Scan.Checks == 7))) {
    Card->Failure = "DMA PIO DIFF";
#endif
  } else if (Scan.Checks != 7) {
    Card->Failure = "STABLE CRC";
  } else if (Scan.Fields || !Scan.Equal) {
    Card->Failure = "GPT DIFF";
  } else {
    return TRUE;
  }
  return FALSE;
}

VOID
A05RescanShow (
  IN CONST A05_CARD  *Card,
  IN UINT32          Stage,
  IN UINT32          Fault,
  IN BOOLEAN         DataMatch,
  IN UINT32          Fields
  )
{
  CHAR8    Line[64];
  BOOLEAN  Passed;
#ifdef A05_QEMU_CROSSCHECK
  CONST A05_CROSS  *Cross;
#endif

  Passed = (Stage == 43) && !Fault && DataMatch && Scan.Confirmed &&
           (Card->Failure == NULL) && Card->Restored && !Card->Quarantine;
#ifdef A05_QEMU_CROSSCHECK
  Cross = A05CrossEvidence ();
  Passed = Passed && Cross->compared && Scan.DmaValid && !Cross->changes &&
           !Cross->different[0] && !Cross->different[1] && !Cross->different[2];
  AsciiSPrint (Line, sizeof (Line), "A05QX1 %a R%u F%u BACK%u DATA%u H%03X N%u W%u L%u V%u",
               Passed ? "OK" : "STOP", Stage, Fault, (UINT32)Card->Restored, (UINT32)DataMatch, Fields,
               Cross->complete, Cross->changes, Cross->first, (UINT32)Scan.DmaValid);
#elif defined (A05_QEMU_SCSI)
  Passed = Passed && (A05VerifiedScsiReads () == 2);
  AsciiSPrint (Line, sizeof (Line), "A05QS1 %a R%u F%u BACK%u DATA%u H%03X CDB%u",
               Passed ? "OK" : "STOP", Stage, Fault, (UINT32)Card->Restored, (UINT32)DataMatch, Fields,
               A05VerifiedScsiReads ());
#else
  AsciiSPrint (Line, sizeof (Line), "A05P18 %a R%u F%u BACK%u DATA%u H%03X",
               Passed ? "OK" : "STOP", Stage, Fault, (UINT32)Card->Restored, (UINT32)DataMatch, Fields);
#endif
  A05Show (0, Line);
#ifdef A05_QEMU_CROSSCHECK
  AsciiSPrint (Line, sizeof (Line), "C%u M%u S%u X%u P%u D%u K%u I%u J%u A%u B%u T%u",
               Scan.Checks, Scan.Multi, Scan.Single, (UINT32)(Stage > 40), (UINT32)(Stage > 42),
               (UINT32)Scan.Confirmed, (UINT32)Scan.CrossChecked, Scan.FirstMulti, Scan.FirstSingle,
               Cross->different[0], Cross->different[1], Cross->different[2]);
#else
  AsciiSPrint (Line, sizeof (Line), "C%u M%u S%u X%u P%u D%u K%u I%u J%u",
               Scan.Checks, Scan.Multi, Scan.Single, (UINT32)(Stage > 40), (UINT32)(Stage > 42),
               (UINT32)Scan.Confirmed, (UINT32)Scan.CrossChecked, Scan.FirstMulti, Scan.FirstSingle);
#endif
  A05Show (1, Line);
  AsciiSPrint (Line, sizeof (Line), "Z%u V%u N%u B%u T%u U%u E%u R%u A%u O%u Y%02X",
               Scan.Zero, Scan.Erased, Scan.Nonzero, Scan.Begin, Scan.End, Scan.Used, Scan.Exact,
               Scan.Ranges, Scan.Anchors, Scan.Offset, Scan.Hypotheses);
  A05Show (2, Line);
  A05Show (3, Passed ? "READ ONLY" :
           (Card->Failure != NULL ? Card->Failure : "RESTORE INCOMPLETE"));
  ZeroMem (&Scan, sizeof (Scan));
}
