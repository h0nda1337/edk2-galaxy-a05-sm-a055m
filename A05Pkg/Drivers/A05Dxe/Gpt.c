// A05P9. Parse the primary GPT entirely inside the pgpt reservation in
// A05M_EUR_OPEN.pit. Never follow an untrusted LBA into another partition.
#include "ReadTest.h"
#include <Uefi/UefiGpt.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/PrintLib.h>

#define PGPT_END       34U
#define FIRST_PART     8192U
#define ARRAY_BYTES    ((PGPT_END - 2U) * SECTOR_BYTES)
#define BOOT_INDEX     35U
#define SUPER_INDEX    44U
#define USER_INDEX     50U

STATIC_ASSERT (sizeof (EFI_PARTITION_TABLE_HEADER) == 92, "Unexpected header size");
STATIC_ASSERT (sizeof (EFI_PARTITION_ENTRY) == 128, "Unexpected entry size");
STATIC_ASSERT (ARRAY_BYTES == SIZE_16KB, "Unexpected PIT size");

// Only geometry is copied for display. The header and entry GUIDs, names,
// CRCs and other bytes from the device are never printed.
typedef struct {
  UINT32   Flags;
  UINT32   Revision;
  UINT32   Size;
  UINT32   My;
  UINT32   Alternate;
  UINT32   First;
  UINT32   Last;
  UINT32   Array;
  UINT32   Count;
  UINT32   Stride;
  UINT32   Index;
  BOOLEAN  Display;
} GPT_STATUS;

STATIC GPT_STATUS  Status;

STATIC
BOOLEAN
Reject (
  IN OUT A05_CARD     *Card,
  IN CONST CHAR8      *Reason,
  IN UINT32           Index
  )
{
  Card->Failure  = Reason;
  Status.Index   = Index;
  Status.Display = TRUE;
  return FALSE;
}

STATIC
BOOLEAN
CheckHeader (
  IN OUT A05_CARD                      *Card,
  IN OUT EFI_PARTITION_TABLE_HEADER    *Gpt
  )
{
  UINT32  Crc;
  UINT32  Span;
  UINT32  Size;
  UINT32  Count;
  UINT32  Stride;
  UINT32  Flags;

  if (Gpt->Header.Signature != EFI_PTAB_HEADER_ID) {
    // Do not decode arbitrary data as header fields.
    Card->Failure = "GPT SIGNATURE";
    return FALSE;
  }

  Size   = Gpt->Header.HeaderSize;
  Count  = Gpt->NumberOfPartitionEntries;
  Stride = Gpt->SizeOfPartitionEntry;
  Flags  = 0;
  if (Gpt->Header.Revision != 0x00010000) {
    Flags |= BIT0;
  }
  if ((Size < sizeof (*Gpt)) || (Size > SECTOR_BYTES)) {
    Flags |= BIT1;
  } else {
    // Use exactly HeaderSize bytes. No sector writes, only a temporary
    // change to the local copy to calculate the specified CRC.
    Crc = Gpt->Header.CRC32;
    Gpt->Header.CRC32 = 0;
    if (CalculateCrc32 (Gpt, Size) != Crc) {
      Flags |= BIT11;
    }
    Gpt->Header.CRC32 = Crc;
    if ((Size > sizeof (*Gpt)) &&
        !IsZeroBuffer ((UINT8 *)Gpt + sizeof (*Gpt), Size - sizeof (*Gpt))) {
      Flags |= BIT12;
    }
  }
  if (Gpt->Header.Reserved != 0) {
    Flags |= BIT2;
  }
  if (Gpt->MyLBA != 1) {
    Flags |= BIT3;
  }
  if (Gpt->AlternateLBA != Card->SectorCount - 1U) {
    Flags |= BIT4;
  }
  if ((Gpt->FirstUsableLBA < PGPT_END) || (Gpt->FirstUsableLBA > FIRST_PART)) {
    Flags |= BIT5;
  }
  if ((Gpt->LastUsableLBA < USERDATA_LBA) ||
      (Gpt->LastUsableLBA > Card->SectorCount - PGPT_END)) {
    Flags |= BIT6;
  }
  if ((Gpt->PartitionEntryLBA < 2) || (Gpt->PartitionEntryLBA >= PGPT_END)) {
    Flags |= BIT7;
  }
  if ((Count < USER_INDEX) || (Count > 128)) {
    Flags |= BIT8;
  }
  if ((Stride != sizeof (EFI_PARTITION_ENTRY)) && (Stride != 2 * sizeof (EFI_PARTITION_ENTRY))) {
    Flags |= BIT9;
  }
  if ((Flags & (BIT7 | BIT8 | BIT9)) == 0) {
    // With these validated widths and counts the product fits in UINT32.
    Span = (Count * Stride + SECTOR_BYTES - 1) / SECTOR_BYTES;
    if (Span > PGPT_END - Gpt->PartitionEntryLBA) {
      Flags |= BIT10;
    }
  }
  if (((Gpt->MyLBA | Gpt->AlternateLBA | Gpt->FirstUsableLBA |
        Gpt->LastUsableLBA | Gpt->PartitionEntryLBA) >> 32) != 0) {
    Flags |= BIT13;
  }

  Status.Flags     = Flags;
  Status.Revision  = Gpt->Header.Revision;
  Status.Size      = Size;
  Status.My        = (UINT32)Gpt->MyLBA;
  Status.Alternate = (UINT32)Gpt->AlternateLBA;
  Status.First     = (UINT32)Gpt->FirstUsableLBA;
  Status.Last      = (UINT32)Gpt->LastUsableLBA;
  Status.Array     = (UINT32)Gpt->PartitionEntryLBA;
  Status.Count     = Count;
  Status.Stride    = Stride;

  if (Flags != 0) {
    return Reject (Card, "GPT HEADER", 0);
  }

#ifdef A05_MSDC_PLL
  Card->HeaderBytes = Size;
#endif
  // Preserve which assumptions of profile 8 differed even after success.
  Card->LayoutVariant = (Size != sizeof (*Gpt) ? BIT0 : 0) |
                        (Gpt->PartitionEntryLBA != 2 ? BIT1 : 0) |
                        (Stride != sizeof (EFI_PARTITION_ENTRY) ? BIT2 : 0);
  return TRUE;
}

STATIC
BOOLEAN
Matches (
  IN CONST EFI_PARTITION_ENTRY  *Entry,
  IN CONST CHAR16               *Name,
  IN UINT32                     Start,
  IN UINT32                     Count
  )
{
  return !IsZeroGuid (&Entry->PartitionTypeGUID) &&
         (Entry->StartingLBA == Start) &&
         ((Count == 0) || (Entry->EndingLBA == (UINT64)Start + Count - 1)) &&
         (CompareMem (Entry->PartitionName, Name, StrSize (Name)) == 0);
}

BOOLEAN
A05ReadGpt (
  IN OUT A05_CARD  *Card,
  OUT UINT8        *Buffer
  )
{
  EFI_PARTITION_TABLE_HEADER  *Gpt;
  EFI_PARTITION_ENTRY         *Entry;
  EFI_PARTITION_ENTRY         *Other;
  UINT8                       *Entries;
  UINT32                      Bytes;
  UINT32                      I;
  UINT32                      J;

  ZeroMem (&Status, sizeof (Status));
  if (!A05ReadSectors (Card, 1, 1, Buffer)) {
    return FALSE;
  }
#ifdef A05_MSDC_OBSERVE
  if (!A05RepeatHeader (Card, Buffer)) {
    return FALSE;
  }
#endif
  Gpt = (EFI_PARTITION_TABLE_HEADER *)Buffer;
  if (!CheckHeader (Card, Gpt)) {
    return FALSE;
  }

  Entries = Buffer + SECTOR_BYTES;
  Bytes   = Status.Count * Status.Stride;
  if (!A05ReadSectors (Card, Status.Array, (Bytes + SECTOR_BYTES - 1) / SECTOR_BYTES, Entries)) {
    return FALSE;
  }
  if (CalculateCrc32 (Entries, Bytes) != Gpt->PartitionEntryArrayCRC32) {
    return Reject (Card, "GPT ARRAY CRC", 0);
  }

  for (I = 0; I < Status.Count; I++) {
    Entry = (EFI_PARTITION_ENTRY *)(Entries + I * Status.Stride);
    if ((Status.Stride > sizeof (*Entry)) &&
        !IsZeroBuffer ((UINT8 *)Entry + sizeof (*Entry), Status.Stride - sizeof (*Entry))) {
      return Reject (Card, "GPT EXTENSION", I + 1);
    }
    if (((I + 1 == BOOT_INDEX) && !Matches (Entry, L"boot", 1102032, 65536)) ||
        ((I + 1 == SUPER_INDEX) && !Matches (Entry, L"super", SUPER_LBA, SUPER_SECTORS)) ||
        ((I + 1 == USER_INDEX) && !Matches (Entry, L"userdata", USERDATA_LBA, 0))) {
      return Reject (Card, "GPT ANCHOR", I + 1);
    }
    if (IsZeroGuid (&Entry->PartitionTypeGUID)) {
      continue;
    }
    if ((Entry->StartingLBA < Gpt->FirstUsableLBA) ||
        (Entry->StartingLBA > Entry->EndingLBA) || (Entry->EndingLBA > Gpt->LastUsableLBA)) {
      return Reject (Card, "GPT RANGE", I + 1);
    }
    for (J = 0; J < I; J++) {
      Other = (EFI_PARTITION_ENTRY *)(Entries + J * Status.Stride);
      if (!IsZeroGuid (&Other->PartitionTypeGUID) &&
          (Entry->StartingLBA <= Other->EndingLBA) && (Entry->EndingLBA >= Other->StartingLBA)) {
        return Reject (Card, "GPT OVERLAP", I + 1);
      }
    }
  }
#ifdef A05_MSDC_REOPEN
  return A05SavePrimary (Card, Buffer, Entries, Bytes);
#else
  return TRUE;
#endif
}

BOOLEAN
A05ReportGpt (
  IN CONST A05_CARD  *Card
  )
{
  CHAR8  Text[64];

  if (!Status.Display) {
    return FALSE;
  }
  AsciiSPrint (Text, sizeof (Text), "STOP  %a F%04X I%u SET %u BACK %u",
               Card->Failure, Status.Flags, Status.Index,
               (UINT32)Card->ClockTouched, (UINT32)Card->Restored);
  A05Show (1, Text);
  // The low words are sufficient for this eMMC. BIT13 marks any
  // unexpected upper word, which always invalidates the header.
  AsciiSPrint (Text, sizeof (Text), "REV %08X SIZE %08X MY %08X ALT %08X",
               Status.Revision, Status.Size, Status.My, Status.Alternate);
  A05Show (2, Text);
  AsciiSPrint (Text, sizeof (Text), "U %08X %08X A %08X N %08X E %08X",
               Status.First, Status.Last, Status.Array, Status.Count, Status.Stride);
  A05Show (3, Text);
  return TRUE;
}
