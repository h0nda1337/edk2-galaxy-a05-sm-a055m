// Physical A05 diagnostic. A bounded, private EFI Block I/O view of the
// system test window, never mounted and never installed as a disk handle.
#include "ReadTest.h"
#include <Uefi/UefiGpt.h>
#include <Protocol/BlockIo.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/PcdLib.h>
#include <Library/PrintLib.h>
#include <Library/TimerLib.h>

STATIC A05_CARD  Card;

STATIC
EFI_STATUS
EFIAPI
ReadWindow (
  IN EFI_BLOCK_IO_PROTOCOL  *This,
  IN UINT32                 MediaId,
  IN EFI_LBA                Lba,
  IN UINTN                  Size,
  OUT VOID                  *Buffer
  )
{
  if ((This == NULL) || (Buffer == NULL) || (((UINTN)Buffer & 3) != 0)) {
    return EFI_INVALID_PARAMETER;
  }
  if (MediaId != This->Media->MediaId) {
    return EFI_MEDIA_CHANGED;
  }
  if ((Size % SECTOR_BYTES != 0) || (Size > SIZE_1MB)) {
    return EFI_BAD_BUFFER_SIZE;
  }
  if ((Lba >= WINDOW_SECTORS) || (Size / SECTOR_BYTES > WINDOW_SECTORS - Lba)) {
    return EFI_INVALID_PARAMETER;
  }
  if (Size == 0) {
    return EFI_SUCCESS;
  }

  return A05ReadSectors (&Card, WINDOW_LBA + (UINT32)Lba, (UINT32)Size / SECTOR_BYTES, Buffer) ?
         EFI_SUCCESS : EFI_DEVICE_ERROR;
}

STATIC
EFI_STATUS
EFIAPI
DenyWrite (
  IN EFI_BLOCK_IO_PROTOCOL  *This,
  IN UINT32                 MediaId,
  IN EFI_LBA                Lba,
  IN UINTN                  Size,
  IN VOID                   *Buffer
  )
{
  return EFI_WRITE_PROTECTED;
}

STATIC
EFI_STATUS
EFIAPI
NoReset (
  IN EFI_BLOCK_IO_PROTOCOL  *This,
  IN BOOLEAN                ExtendedVerification
  )
{
  return EFI_UNSUPPORTED;
}

STATIC
EFI_STATUS
EFIAPI
NoCache (
  IN EFI_BLOCK_IO_PROTOCOL  *This
  )
{
  return EFI_SUCCESS;
}

STATIC EFI_BLOCK_IO_MEDIA  Media = {
  .MediaId      = 1,
  .MediaPresent = TRUE,
  .ReadOnly     = TRUE,
  .BlockSize    = SECTOR_BYTES,
  .IoAlign      = sizeof (UINT32),
  .LastBlock    = WINDOW_SECTORS - 1
};

STATIC EFI_BLOCK_IO_PROTOCOL  Window = {
  EFI_BLOCK_IO_PROTOCOL_REVISION, &Media, NoReset, ReadWindow, DenyWrite, NoCache
};

#ifndef A05_MSDC_GPT
STATIC
BOOLEAN
Partition (
  IN CONST EFI_PARTITION_ENTRY  *Entry,
  IN CONST CHAR16               *Name,
  IN UINT32                     Start,
  IN UINT32                     Count
  )
{
  return !IsZeroGuid (&Entry->PartitionTypeGUID) &&
         (Entry->StartingLBA == Start) && (Entry->EndingLBA == (UINT64)Start + Count - 1) &&
         (CompareMem (Entry->PartitionName, Name, StrSize (Name)) == 0);
}
#endif

STATIC
BOOLEAN
CheckTable (
  OUT UINT8  *Buffer
  )
{
#ifdef A05_MSDC_GPT
  if (!A05ReadGpt (&Card, Buffer)) {
    return FALSE;
  }
#else
  EFI_PARTITION_TABLE_HEADER  *Gpt;
  EFI_PARTITION_ENTRY         *Entries;
  UINT32                      Crc;
  UINT32                      Bytes;
  UINT32                      I;

  if (!A05ReadSectors (&Card, 1, 1, Buffer)) {
    return FALSE;
  }

  Gpt = (EFI_PARTITION_TABLE_HEADER *)Buffer;
  if ((Gpt->Header.Signature != EFI_PTAB_HEADER_ID) || (Gpt->Header.Revision != 0x10000) ||
      (Gpt->Header.HeaderSize != sizeof (*Gpt)) || (Gpt->Header.Reserved != 0) ||
      (Gpt->MyLBA != 1) || (Gpt->AlternateLBA != Card.SectorCount - 1) ||
      (Gpt->FirstUsableLBA < 34) || (Gpt->FirstUsableLBA > 1102032) ||
      (Gpt->LastUsableLBA < USERDATA_LBA) ||
      (Gpt->LastUsableLBA >= Card.SectorCount - 33) ||
      (Gpt->PartitionEntryLBA != 2) || (Gpt->NumberOfPartitionEntries < 50) ||
      (Gpt->NumberOfPartitionEntries > 128) ||
      (Gpt->SizeOfPartitionEntry != sizeof (EFI_PARTITION_ENTRY))) {
    Card.Failure = "GPT LAYOUT";
    return FALSE;
  }

  Crc = Gpt->Header.CRC32;
  Gpt->Header.CRC32 = 0;
  if (CalculateCrc32 (Gpt, sizeof (*Gpt)) != Crc) {
    Card.Failure = "GPT CRC";
    return FALSE;
  }

  Entries = (EFI_PARTITION_ENTRY *)(Buffer + SECTOR_BYTES);
  Bytes   = Gpt->NumberOfPartitionEntries * sizeof (*Entries);
  if (!A05ReadSectors (&Card, 2, (Bytes + SECTOR_BYTES - 1) / SECTOR_BYTES, Entries)) {
    return FALSE;
  }
  if ((CalculateCrc32 (Entries, Bytes) != Gpt->PartitionEntryArrayCRC32) ||
      !Partition (&Entries[34], L"boot", 1102032, 65536) ||
      !Partition (&Entries[43], L"super", SUPER_LBA, SUPER_SECTORS) ||
      IsZeroGuid (&Entries[49].PartitionTypeGUID) || (Entries[49].StartingLBA != USERDATA_LBA) ||
      (CompareMem (Entries[49].PartitionName, L"userdata", sizeof (L"userdata")) != 0)) {
    Card.Failure = "GPT ENTRIES";
    return FALSE;
  }

  for (I = 0; I < Gpt->NumberOfPartitionEntries; I++) {
    if (IsZeroGuid (&Entries[I].PartitionTypeGUID)) {
      continue;
    }
    if ((Entries[I].StartingLBA < Gpt->FirstUsableLBA) ||
        (Entries[I].StartingLBA > Entries[I].EndingLBA) ||
        (Entries[I].EndingLBA > Gpt->LastUsableLBA) ||
        ((I != 43) && (Entries[I].StartingLBA < SUPER_LBA + SUPER_SECTORS) &&
         (Entries[I].EndingLBA >= SUPER_LBA))) {
      Card.Failure = "GPT CONFLICT";
      return FALSE;
    }
  }

#endif
  Card.GptVerified = TRUE;
  if (!A05ReadSectors (&Card, SUPER_LBA + 8, 1, Buffer) ||
      !A05ReadSectors (&Card, SUPER_LBA + 16, 1, Buffer + SECTOR_BYTES)) {
    return FALSE;
  }
  // Both copies of Android LP geometry. This compact fingerprint of the
  // public layout (including its embedded SHA-256) is only a format check.
  // Never treat CRC32 as authentication of the firmware.
  if ((ReadUnaligned32 ((UINT32 *)Buffer) != 0x616C4467U) ||
      (ReadUnaligned32 ((UINT32 *)(Buffer + 4)) != 52) ||
      (ReadUnaligned32 ((UINT32 *)(Buffer + 40)) != SIZE_64KB) ||
      (ReadUnaligned32 ((UINT32 *)(Buffer + 44)) != 2) ||
      (ReadUnaligned32 ((UINT32 *)(Buffer + 48)) != SIZE_4KB) ||
      (CalculateCrc32 (Buffer, 52) != 0xCCCE93B7U) ||
      (CompareMem (Buffer, Buffer + SECTOR_BYTES, 52) != 0)) {
    Card.Failure = "LP GEOMETRY";
    return FALSE;
  }
  Card.Verified = TRUE;
  return TRUE;
}

#ifndef A05_MSDC_GPT
STATIC
BOOLEAN
Run (
  IN UINTN        Row,
  IN CONST CHAR8  *Label,
  IN UINT32       Size,
  IN UINT32       Count,
  IN BOOLEAN      Random,
  OUT UINT8       *Buffer,
  IN CONST UINT8  *Reference
  )
{
  UINT64  Ticks[256];
  UINT64  Start;
  UINT64  Begin;
  UINT64  Elapsed;
  UINT64  Total;
  UINT64  Rate;
  UINT32  Page;
  UINT32  Offset;
  UINT32  Index;
  UINT32  J;
  CHAR8   Text[64];

  if ((Count == 0) || (Count > ARRAY_SIZE (Ticks))) {
    return FALSE;
  }

  A05Show (Row, Label);
  Page  = 8191;
  Start = GetPerformanceCounter ();
  for (Index = 0; Index < Count; Index++) {
    Page   = (Page * 1664525U + 1013904223U) & 0xFFFFU;
    Offset = Random ? Page * SIZE_4KB : Index * Size;
    Begin  = GetPerformanceCounter ();
    if (EFI_ERROR (Window.ReadBlocks (&Window, Media.MediaId, Offset / SECTOR_BYTES, Size, Buffer))) {
      return FALSE;
    }
    Elapsed = GetPerformanceCounter () - Begin;
    if ((Elapsed == 0) || (Elapsed > Card.Frequency) ||
        (GetPerformanceCounter () - Start > 4 * Card.Frequency)) {
      Card.Failure = "TIMING LIMIT";
      return FALSE;
    }
    if ((Offset == 0) && (CompareMem (Buffer, Reference, SIZE_4KB) != 0)) {
      Card.Failure = "UNSTABLE READ";
      return FALSE;
    }
    Ticks[Index] = Elapsed;
  }

  Total = GetPerformanceCounter () - Start;
  if ((Total == 0) || (Total > 5 * Card.Frequency)) {
    Card.Failure = "NO TIME";
    return FALSE;
  }
  // Sort only after measuring wall time. Same nearest-rank definition as
  // the One UI reference. Show tenths of a decimal MB/s and microseconds.
  for (Index = 1; Index < Count; Index++) {
    Elapsed = Ticks[Index];
    for (J = Index; (J != 0) && (Ticks[J - 1] > Elapsed); J--) {
      Ticks[J] = Ticks[J - 1];
    }
    Ticks[J] = Elapsed;
  }
  Rate = DivU64x64Remainder ((UINT64)Size * Count * Card.Frequency, Total * 100000, NULL);
  AsciiSPrint (
    Text, sizeof (Text), "%a %Lu.%Lu MB/S  P50 %Lu US  P95 %Lu US",
    Label, Rate / 10, Rate % 10,
    (Ticks[(Count - 1) / 2] * 1000000 + Card.Frequency / 2) / Card.Frequency,
    (Ticks[(Count * 95 + 99) / 100 - 1] * 1000000 + Card.Frequency / 2) / Card.Frequency
    );
  A05Show (Row, Text);
  return TRUE;
}
#endif

STATIC
VOID
ShowCard (
  IN CONST CHAR8  *Method
  )
{
#ifdef A05_MSDC_OBSERVE
#ifdef A05_MSDC_REOPEN
  A05ShowLink (&Card, Method);
#else
  A05ShowLink (&Card, Card.Fast ? "X3" : Method);
#endif
#else
  CHAR8        Text[64];
  UINT64       Tenths;
  CONST CHAR8  *Timing;
#ifdef A05_MSDC_GPT
  CONST CHAR8  *Suffix;
#endif

  Timing = (Card.Timing == 3) ? "HS400" : (Card.Timing == 2) ? "HS200" :
           (Card.Timing == 1) ? "HS" : "LEGACY";
  // There are 2^21 sectors of 512 bytes per GiB.
  Tenths = ((UINT64)Card.SectorCount * 10 + (1U << 20)) >> 21;
#ifdef A05_MSDC_GPT
#ifdef A05_MSDC_SYSTEM
  Suffix = " S99 X3";
#elif defined (A05_MSDC_CRC)
  Suffix = " F33 X3";
#elif defined (A05_MSDC_VERIFY)
  Suffix = " C33 X3";
#else
  Suffix = " X3";
#endif
  AsciiSPrint (Text, sizeof (Text), "A05 EMMC %u %Lu.%Lu GIB %a %a QD1 T%02X V%02X%a",
               Card.SectorCount, Tenths / 10, Tenths % 10, Timing, Method,
               Card.DeviceType, Card.LayoutVariant, Card.Fast ? Suffix : "");
#else
  AsciiSPrint (Text, sizeof (Text), "A05 EMMC %u SECTORS %Lu.%Lu GIB %a %a QD1",
               Card.SectorCount, Tenths / 10, Tenths % 10, Timing, Method);
#endif
  A05Show (0, Text);
#endif
}

VOID
A05RunReadTest (
  VOID
  )
{
  UINT8  *Allocation;
  UINT8  *Buffer;
  UINT8  *Reference;
  CHAR8  Text[64];
  UINTN  Row;

  if (!FeaturePcdGet (PcdA05EmmcRead) || !A05OpenScreen ()) {
    return;
  }
  A05Show (0, "A05 EMMC  READ ONLY  CHECKING HOST");
  A05Show (1, "");
  A05Show (2, "");
  A05Show (3, "");
  Allocation = AllocatePages (EFI_SIZE_TO_PAGES (TEST_BYTES));
  if (Allocation == NULL) {
    A05Show (1, "STOP MEMORY");
    return;
  }
  Buffer = Allocation + DATA_OFFSET;
  Reference = Allocation + TEST_BYTES - SIZE_4KB;
  Row = 1;
  if (!A05CardOpen (&Card)) {
    goto Finish;
  }
#ifdef A05_MSDC_OBSERVE
  if (!A05ObserveClock (&Card, TRUE)) {
    goto Finish;
  }
#endif
  ShowCard ("PIO");
  A05Show (1, "CHECKING GPT AND SUPER");
  if (!CheckTable (Buffer)) {
    goto Finish;
  }

  if (EFI_ERROR (Window.ReadBlocks (&Window, Media.MediaId, 0, SIZE_4KB, Reference))) {
    goto Finish;
  }
#ifdef A05_MSDC_VERIFY
  if (!A05CheckPayload (&Card, &Window, Buffer, Reference)) {
    goto Finish;
  }
#endif
#ifdef A05_MSDC_DMA
  A05Show (1, "CHECKING DMA AGAINST PIO");
#ifdef A05_MSDC_OBSERVE
  if (!A05ObserveClock (&Card, FALSE)) {
    goto Finish;
  }
#endif
  if (!FeaturePcdGet (PcdA05EmmcDma) || !A05DmaOpen (&Card, Allocation) ||
      EFI_ERROR (Window.ReadBlocks (&Window, Media.MediaId, 0, SIZE_4KB, Buffer))) {
    goto Finish;
  }
  if (CompareMem (Buffer, Reference, SIZE_4KB) != 0) {
    Card.Failure = "DMA MISMATCH";
    goto Finish;
  }
#ifdef A05_MSDC_VERIFY
  if (!A05CheckPayload (&Card, &Window, Buffer, Reference)) {
    goto Finish;
  }
#endif
  ShowCard ("DMA");
#endif
#ifdef A05_MSDC_GPT
#ifdef A05_MSDC_REOPEN
  if (!A05Reopen (&Card, Buffer, A05ReopenReference ())) {
#else
  if (!A05MeasureRounds (&Card, &Window, Buffer, Reference)) {
#endif
    goto Finish;
  }
#ifdef A05_MSDC_OBSERVE
  if (!A05ObserveClock (&Card, FALSE)) {
    goto Finish;
  }
#endif
#else
  if (!Run (1, "SEQ 1M", SIZE_1MB, 16, FALSE, Buffer, Reference)) {
    goto Finish;
  }
  Row = 2;
  if (!Run (2, "SEQ 128K", SIZE_128KB, 128, FALSE, Buffer, Reference)) {
    goto Finish;
  }
  Row = 3;
  if (!Run (3, "RND 4K", SIZE_4KB, 256, TRUE, Buffer, Reference)) {
    goto Finish;
  }
#endif
  Row = 4;

Finish:
  A05CardClose (&Card);
#ifdef A05_MSDC_REOPEN
  if (A05ShowReopen (&Card)) {
    Row = 4;
  }
#elif defined (A05_MSDC_GPT)
  if (Row == 4) {
    if ((Card.Failure == NULL) && Card.Restored && !Card.Quarantine) {
      A05ReportRounds ();
    } else {
      Row = 1;
    }
  }
#else
  if ((Row == 4) && (Card.Failure != NULL)) {
    Row = 3;
  }
#endif
  if (Row < 4) {
    AsciiSPrint (Text, sizeof (Text), "STOP  %a", Card.Failure == NULL ? "READ FAILED" : Card.Failure);
    A05Show (Row, Text);
#ifdef A05_MSDC_CLOCK
#ifdef A05_MSDC_GPT
    if (!A05ReportGpt (&Card) && Card.Sampled) {
#else
    if ((Row == 1) && Card.Sampled) {
#endif
      A05ReportHost (&Card);
    }
#endif
  }
#ifdef A05_MSDC_DMA
  if (Card.Quarantine) {
    return;
  }
#endif
#ifdef A05_MSDC_VERIFY
  A05ReleasePayload ();
#endif
  ZeroMem (Allocation, TEST_BYTES);
  FreePages (Allocation, EFI_SIZE_TO_PAGES (TEST_BYTES));
}
