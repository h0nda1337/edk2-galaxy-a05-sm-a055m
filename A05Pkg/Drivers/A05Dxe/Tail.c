// P17 and P18. Never infer a replacement GPT or follow any partition from the backup.
#include "Tail.h"
#include <Library/A05PioReader.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/PrintLib.h>
#include <Uefi/UefiGpt.h>

#if !defined (A05_MSDC_TAIL) || !defined (A05_MSDC_REOPEN) || defined (A05_LAB_COW)
#error This is a read-only DXE diagnostic.
#endif

#define LAST_LBA     (A05_SECTORS - 1U)
#define FIRST_TAIL   (LAST_LBA - 32U)
#define ENTRY_BYTES  128U

STATIC_ASSERT (sizeof (EFI_PARTITION_TABLE_HEADER) == 92, "Unexpected GPT header");
STATIC_ASSERT (sizeof (EFI_PARTITION_ENTRY) == ENTRY_BYTES, "Unexpected GPT stride");
STATIC_ASSERT (ENTRY_BYTES * 128U == 32 * SECTOR_BYTES, "Unexpected reservation");

typedef struct {
  UINT32   Fields;
  UINT32   Entries;
  UINT32   First;
  UINT32   Changes;
  UINT32   Anchors;
  UINT32   FirstRange;
  UINT32   Invalid;
  UINT32   Span;
  BOOLEAN  Header;
  BOOLEAN  Checked;
  BOOLEAN  Repeated;
  BOOLEAN  Stable;
} TAIL_STATUS;

STATIC TAIL_STATUS  Status;
STATIC UINT64       HeaderCopy[SECTOR_BYTES / sizeof (UINT64)];
#ifdef A05_MSDC_RESCAN
#include "Rescan.h"
#else
STATIC UINT64       ArrayCopy[SIZE_16KB / sizeof (UINT64)];
#endif

STATIC
BOOLEAN
Stop (
  IN OUT A05_CARD  *Card,
  IN CONST CHAR8   *Reason
  )
{
  Card->Failure = Reason;
  return FALSE;
}

// The primary was already validated by Gpt.c, saved and read back. Validate
// the secondary independently. In particular NEVER use its low LBA word or
// multiply its entry count until all full-width bounds have been established.
BOOLEAN
A05TailHeader (
  IN     CONST UINT8  *Primary,
  IN     UINT8        *Sector,
  OUT    UINT32       *Start,
  OUT    UINT32       *Span,
  IN OUT A05_CARD     *Card
  )
{
  CONST EFI_PARTITION_TABLE_HEADER  *P;
  EFI_PARTITION_TABLE_HEADER        *B;
  UINT32                            Size;
  UINT32                            Saved;
  UINT32                            Crc;
  UINT32                            Count;
  UINT32                            Mask;
  UINT32                            Blocks;

  ZeroMem (&Status, sizeof (Status));
  *Start = 0;
  *Span  = 0;
  P = (CONST EFI_PARTITION_TABLE_HEADER *)Primary;
  B = (EFI_PARTITION_TABLE_HEADER *)Sector;
  if (B->Header.Signature != EFI_PTAB_HEADER_ID) {
    return Stop (Card, "TAIL SIGNATURE");
  }
  Size = B->Header.HeaderSize;
  if (((Size != sizeof (*B)) && (Size != SECTOR_BYTES)) ||
      (B->Header.Revision != 0x00010000) || (B->Header.Reserved != 0) ||
      !IsZeroBuffer (Sector + sizeof (*B), SECTOR_BYTES - sizeof (*B))) {
    return Stop (Card, "TAIL HEADER");
  }
  Saved = B->Header.CRC32;
  B->Header.CRC32 = 0;
  Crc = CalculateCrc32 (Sector, Size);
  B->Header.CRC32 = Saved;
  if (Crc != Saved) {
    return Stop (Card, "TAIL CRC");
  }
  Status.Header = TRUE;
  CopyMem (HeaderCopy, Sector, SECTOR_BYTES);
  Count = B->NumberOfPartitionEntries;
  Mask = 0;
  if (B->MyLBA != LAST_LBA)                                     { Mask |= BIT0; }
  if (B->AlternateLBA != 1)                                     { Mask |= BIT1; }
  if (B->FirstUsableLBA != P->FirstUsableLBA)                   { Mask |= BIT2; }
  if (B->LastUsableLBA != P->LastUsableLBA)                     { Mask |= BIT3; }
  if (!CompareGuid (&B->DiskGUID, &P->DiskGUID))                { Mask |= BIT4; }
  if (Count != P->NumberOfPartitionEntries)                     { Mask |= BIT5; }
  if (B->SizeOfPartitionEntry != ENTRY_BYTES)                   { Mask |= BIT6; }
  if (B->PartitionEntryArrayCRC32 != P->PartitionEntryArrayCRC32) { Mask |= BIT7; }
  if ((Count < 50) || (Count > 128))                            { Mask |= BIT8; }
  if ((P->LastUsableLBA >= FIRST_TAIL) || (B->FirstUsableLBA < 34) ||
      (B->FirstUsableLBA > 8192) || (B->LastUsableLBA < USERDATA_LBA) ||
      (B->LastUsableLBA >= FIRST_TAIL)) {
    Mask |= BIT9;
  }
  Blocks = 0;
  if ((Mask & (BIT6 | BIT8)) == 0) {
    Blocks = (Count * ENTRY_BYTES + SECTOR_BYTES - 1) / SECTOR_BYTES;
  }
  if ((B->PartitionEntryLBA < FIRST_TAIL) || (B->PartitionEntryLBA >= LAST_LBA) ||
      (B->PartitionEntryLBA > LAST_LBA - Blocks)) {
    Mask |= BIT10;
  }
  Status.Fields = Mask;
  if ((Mask & (BIT0 | BIT1 | BIT6 | BIT8 | BIT9 | BIT10)) != 0) {
    return Stop (Card, "TAIL UNSAFE");
  }
  // A difference is evidence, never authority. The old and new tables may
  // have different counts. Accept only LBAs in the fixed 32-sector reserve.
  Status.Span = Blocks;
  *Start = (UINT32)B->PartitionEntryLBA;
  *Span  = Blocks;
  return TRUE;
}

#ifdef A05_MSDC_RESCAN
CONST UINT8 *
A05TailSaved (
  OUT UINT32  *Fields
  )
{
  *Fields = Status.Fields;
  return Status.Header ? (CONST UINT8 *)HeaderCopy : NULL;
}

VOID
A05TailShow (
  IN CONST A05_CARD  *Card,
  IN CONST UINT8     *Primary,
  IN UINT32          Stage,
  IN UINT32          Fault,
  IN BOOLEAN         DataMatch
  )
{
  (VOID)Primary;
  A05RescanShow (Card, Stage, Fault, DataMatch, Status.Fields);
  ZeroMem (HeaderCopy, sizeof (HeaderCopy));
  ZeroMem (&Status, sizeof (Status));
}
#else
STATIC
UINT32
Differences (
  IN CONST EFI_PARTITION_ENTRY  *A,
  IN CONST EFI_PARTITION_ENTRY  *B
  )
{
  UINT32  Mask;

  Mask = 0;
  if (IsZeroGuid (&A->PartitionTypeGUID) != IsZeroGuid (&B->PartitionTypeGUID)) {
    Mask |= BIT0;
  }
  if (!CompareGuid (&A->PartitionTypeGUID, &B->PartitionTypeGUID))     { Mask |= BIT1; }
  if (!CompareGuid (&A->UniquePartitionGUID, &B->UniquePartitionGUID)) { Mask |= BIT2; }
  if (A->StartingLBA != B->StartingLBA)                                { Mask |= BIT3; }
  if (A->EndingLBA != B->EndingLBA)                                    { Mask |= BIT4; }
  if (A->Attributes != B->Attributes)                                  { Mask |= BIT5; }
  if (CompareMem (A->PartitionName, B->PartitionName, sizeof (A->PartitionName)) != 0) {
    Mask |= BIT6;
  }
  return Mask;
}

STATIC
UINT32
CheckRanges (
  IN CONST EFI_PARTITION_TABLE_HEADER  *Table,
  IN CONST EFI_PARTITION_ENTRY         *Array
  )
{
  UINT32                     Invalid;
  UINT32                     I;
  UINT32                     J;
  CONST EFI_PARTITION_ENTRY  *Entry;

  Invalid = 0;
  for (I = 0; I < Table->NumberOfPartitionEntries; I++) {
    Entry = &Array[I];
    if (IsZeroGuid (&Entry->PartitionTypeGUID)) {
      continue;
    }
    if ((Entry->StartingLBA < Table->FirstUsableLBA) || (Entry->StartingLBA > Entry->EndingLBA) ||
        (Entry->EndingLBA > Table->LastUsableLBA)) {
      Invalid |= BIT0;
    }
    for (J = 0; J < I; J++) {
      if (!IsZeroGuid (&Array[J].PartitionTypeGUID) && (Entry->StartingLBA <= Array[J].EndingLBA) &&
          (Entry->EndingLBA >= Array[J].StartingLBA)) {
        Invalid |= BIT1;
      }
    }
  }
  return Invalid;
}

BOOLEAN
A05TailEntries (
  IN     CONST UINT8  *Primary,
  IN     CONST UINT8  *Entries,
  IN OUT A05_CARD     *Card
  )
{
  CONST EFI_PARTITION_TABLE_HEADER  *P;
  CONST EFI_PARTITION_TABLE_HEADER  *B;
  CONST EFI_PARTITION_ENTRY         *Left;
  CONST EFI_PARTITION_ENTRY         *Right;
  CONST EFI_PARTITION_ENTRY         *A;
  CONST EFI_PARTITION_ENTRY         *Z;
  STATIC CONST EFI_PARTITION_ENTRY  Empty = { 0 };
  UINT32                            I;
  UINT32                            Diff;

  if (!Status.Header || !Status.Span || Status.Checked || (Status.Span > 32)) {
    return Stop (Card, "TAIL ORDER");
  }
  P = (CONST EFI_PARTITION_TABLE_HEADER *)Primary;
  B = (CONST EFI_PARTITION_TABLE_HEADER *)HeaderCopy;
  CopyMem (ArrayCopy, Entries, Status.Span * SECTOR_BYTES);
  if (CalculateCrc32 (ArrayCopy, B->NumberOfPartitionEntries * ENTRY_BYTES) != B->PartitionEntryArrayCRC32) {
    return Stop (Card, "TAIL ARRAY CRC");
  }
  Status.Checked = TRUE;
  Left = (CONST EFI_PARTITION_ENTRY *)(Primary + SECTOR_BYTES);
  Right = (CONST EFI_PARTITION_ENTRY *)Entries;
  Status.Invalid = CheckRanges (B, Right);
  for (I = 0; I < MAX (P->NumberOfPartitionEntries, B->NumberOfPartitionEntries); I++) {
    // A missing slot compares as zero. Never turn sector padding into an entry.
    A = (I < P->NumberOfPartitionEntries) ? &Left[I] : &Empty;
    Z = (I < B->NumberOfPartitionEntries) ? &Right[I] : &Empty;
    if (CompareMem (A, Z, ENTRY_BYTES) == 0) {
      continue;
    }
    Diff = Differences (A, Z);
    if ((A == &Empty) || (Z == &Empty) || (Diff == 0)) {
      Diff |= BIT7;
    }
    Status.Entries |= Diff;
    if (!Status.First) {
      Status.First = I + 1;
    }
    if (!Status.FirstRange && (Diff & (BIT0 | BIT3 | BIT4))) {
      Status.FirstRange = I + 1;
    }
    Status.Changes++;
    switch (I + 1) {
      case 35: Status.Anchors |= BIT0; break;
      case 44: Status.Anchors |= BIT1; break;
      case 50: Status.Anchors |= BIT2; break;
    }
  }
  return TRUE;
}

BOOLEAN
A05TailRepeat (
  IN     CONST UINT8  *Copy,
  IN     BOOLEAN      Header,
  IN OUT A05_CARD     *Card
  )
{
  if (!Status.Checked || (Header != Status.Repeated) || Status.Stable) {
    return Stop (Card, "TAIL ORDER");
  }
  if (Header) {
    if (CompareMem (HeaderCopy, Copy, SECTOR_BYTES) != 0) {
      return Stop (Card, "HEADER CHANGED");
    }
    Status.Stable = TRUE;
  } else {
    if (CompareMem (ArrayCopy, Copy, Status.Span * SECTOR_BYTES) != 0) {
      return Stop (Card, "TABLE CHANGED");
    }
    Status.Repeated = TRUE;
  }
  return TRUE;
}

STATIC
CONST CHAR8 *
Difference (
  VOID
  )
{
  if ((Status.Entries == 0) && (Status.Invalid == 0) && (Status.Fields & BIT5) &&
      !(Status.Fields & ~(BIT5 | BIT7))) {
    return "PAD";
  }
  return "DIFF";
}

BOOLEAN
A05TailResult (
  IN OUT A05_CARD  *Card
  )
{
  if (!Status.Stable) {
    return Stop (Card, "TAIL ORDER");
  }
  if (Status.Fields || Status.Entries || Status.Invalid) {
    return Stop (Card, Difference ());
  }
  return TRUE;
}

STATIC
VOID
Geometry (
  IN UINT32                            Row,
  IN CONST EFI_PARTITION_TABLE_HEADER  *H,
  IN CONST EFI_PARTITION_ENTRY         *Entries
  )
{
  CHAR8   Line[64];
  UINT32  Used;
  UINT32  I;

  Used = 0;
  if (Entries != NULL) {
    for (I = 0; I < H->NumberOfPartitionEntries; I++) {
      Used += !IsZeroGuid (&Entries[I].PartitionTypeGUID);
    }
  }
  // Clamp invalid values before formatting. U0 on an unchecked copy is
  // not an observation. C1 in line 4 is required to interpret its count.
  AsciiSPrint (Line, sizeof (Line), "%a Z%u N%u S%u A%u F%u L%u U%u",
               Row == 1 ? "P" : "B", H->Header.HeaderSize,
               MIN (H->NumberOfPartitionEntries, 999U), MIN (H->SizeOfPartitionEntry, 9999U),
               (UINT32)MIN (H->PartitionEntryLBA, 999999999U), (UINT32)MIN (H->FirstUsableLBA, 999999999U),
               (UINT32)MIN (H->LastUsableLBA, 999999999U), Used);
  A05Show (Row, Line);
}

VOID
A05TailShow (
  IN CONST A05_CARD  *Card,
  IN CONST UINT8     *Primary,
  IN UINT32          Stage,
  IN UINT32          Fault,
  IN BOOLEAN         DataMatch
  )
{
  CHAR8        Line[64];
  CONST CHAR8  *Verdict;
  CONST CHAR8  *Detail;

  Verdict = "STOP";
  Detail = Card->Failure ? Card->Failure : "RESTORE INCOMPLETE";
  if (Status.Stable && (Stage == 8) && DataMatch && !Fault && Card->Restored && !Card->Quarantine) {
    if ((Card->Failure == NULL) && !Status.Fields && !Status.Entries && !Status.Invalid) {
      Verdict = "OK";
      Detail = "READ ONLY";
    } else if ((Status.Fields || Status.Entries || Status.Invalid) &&
               (Card->Failure != NULL) && (AsciiStrCmp (Card->Failure, Difference ()) == 0)) {
      Verdict = Difference ();
    }
  }
  AsciiSPrint (Line, sizeof (Line), "A05P17 %a R%u F%u BACK%u DATA%u H%03X E%02X",
               Verdict, Stage, Fault, (UINT32)Card->Restored, (UINT32)DataMatch, Status.Fields, Status.Entries);
  A05Show (0, Line);
  Geometry (1, (CONST EFI_PARTITION_TABLE_HEADER *)Primary,
            (CONST EFI_PARTITION_ENTRY *)(Primary + SECTOR_BYTES));
  if (Status.Header) {
    Geometry (2, (CONST EFI_PARTITION_TABLE_HEADER *)HeaderCopy,
              Status.Checked ? (CONST EFI_PARTITION_ENTRY *)ArrayCopy : NULL);
  } else {
    A05Show (2, "B UNVERIFIED");
  }
  AsciiSPrint (Line, sizeof (Line), "C%u X%u I%u D%u G%u A%u Q%u %a",
               (UINT32)Status.Checked, (UINT32)Status.Stable, Status.First, Status.Changes,
               Status.FirstRange, Status.Anchors, Status.Invalid, Detail);
  A05Show (3, Line);
  ZeroMem (ArrayCopy, sizeof (ArrayCopy));
  ZeroMem (HeaderCopy, sizeof (HeaderCopy));
  ZeroMem (&Status, sizeof (Status));
}
#endif
