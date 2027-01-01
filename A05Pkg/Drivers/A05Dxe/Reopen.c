// P16 through P18. Hand an idle, selected card to the read engine also built for the
// Windows ARM64 virtual adapter. Runs in DXE, never loads Windows or StorPort.
#include "Msdc.h"
#include <PiDxe.h>
#include <A05MemoryReport.h>
#include <Library/A05EarlyMemoryLib.h>
#include <Library/A05PioRead.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/HobLib.h>
#include <Library/IoLib.h>
#include <Library/PrintLib.h>
#include <Library/TimerLib.h>
#include <Uefi/UefiGpt.h>
#ifdef A05_MSDC_TAIL
#include "Tail.h"
#ifdef A05_MSDC_RESCAN
#include "Rescan.h"
#ifdef A05_QEMU_CROSSCHECK
#include "Crosscheck.h"
#endif
#ifdef A05_QEMU_SCSI
#include "ScsiWindow.h"
#endif
#endif
#define SAMPLE_STEP  4
#else
#define SAMPLE_STEP  6
#endif

#if !defined (A05_MSDC_REOPEN) || !defined (A05_MSDC_PLL) || defined (A05_LAB_COW)
#error Only read-only handoff profiles may build this adapter.
#endif

#define LAST_BLOCK    (A05_SECTORS - 1U)
#define TAIL_START    (LAST_BLOCK - 32U)
#define HEADER_SIZE   sizeof (EFI_PARTITION_TABLE_HEADER)

STATIC_ASSERT (sizeof (A05_PIO_READER) < RECEIVE_BYTES, "Reader exceeds the retired DMA buffer");
STATIC_ASSERT (A05_MAX_BYTES == SIZE_64KB, "Unexpected transfer size");
STATIC_ASSERT (A05_SECTOR_SIZE == SECTOR_BYTES, "Wrong sector size");
STATIC_ASSERT (WINDOW_LBA + A05_MAX_SECTORS <= WINDOW_LBA + WINDOW_SECTORS, "Outside window");

typedef struct {
  UINT32 BusConfig;
  UINT32 Interrupts;
  UINT32 IoControl;
  UINT32 Patch[3];
  UINT32 Stage;
  UINT32 Fault;
  UINT32 Count;
#ifdef A05_MSDC_TAIL
  UINT32  TailLba;
  BOOLEAN DataMatch;
#else
  UINT32 TailSize;
#endif
  UINT32 TailSpan;
  UINT32 Spare;
  UINT32 Base;
  UINT32 Banks;
  UINT32 Ram;
  UINT32 Level;
  UINT32 LastEvent;
} REOPEN_STATUS;

STATIC REOPEN_STATUS  Report;
// Only in RAM. Clear even if the first reader fails a later check.
STATIC UINT64  Primary[33 * SECTOR_BYTES / sizeof (UINT64)];

STATIC
BOOLEAN
Reject (
  IN OUT A05_CARD     *Card,
  IN CONST CHAR8      *Reason
  )
{
  Card->Failure = Reason;
  return FALSE;
}

#ifdef A05_QEMU_CROSSCHECK
STATIC A05_CROSS  Cross;

const A05_CROSS *
A05CrossEvidence (
  VOID
  )
{
  return &Cross;
}

STATIC
BOOLEAN
CrossCapture (
  IN OUT A05_CARD  *Card,
  IN OUT UINT8     *Buffer
  )
{
  CONST EFI_PARTITION_TABLE_HEADER  *Header;

  Header = (CONST EFI_PARTITION_TABLE_HEADER *)Primary;
  if ((Header->AlternateLBA != A05_SECTORS - 1U) ||
      (Header->LastUsableLBA != A05_CROSS_LBA - 1U) ||
      (Header->FirstUsableLBA != 34) || (Header->PartitionEntryLBA != 2) ||
      (Header->SizeOfPartitionEntry != 128) ||
      (Header->NumberOfPartitionEntries != Report.Count)) {
    return Reject (Card, "CROSS PROFILE");
  }
  if (!A05CrossCapture (&Cross, Card, Buffer, A05CrossReadPage)) {
    return (Card->Failure != NULL) ? FALSE : Reject (Card, "CROSS READ");
  }
  return TRUE;
}
#endif

BOOLEAN
A05SavePrimary (
  IN OUT A05_CARD  *Card,
  IN CONST UINT8   *Header,
  IN CONST UINT8   *Entries,
  IN UINT32        Bytes
  )
{
  if ((Card->SectorCount != A05_SECTORS) || (Card->LayoutVariant != 1) ||
      (Card->HeaderBytes != SECTOR_BYTES) || (Bytes < 50 * 128) || (Bytes > SIZE_16KB) ||
      ((Bytes % 128) != 0)) {
    return Reject (Card, "PRIMARY PROFILE");
  }
  Report.Count = Bytes / 128;
  CopyMem (Primary, Header, SECTOR_BYTES);
  CopyMem ((UINT8 *)Primary + SECTOR_BYTES, Entries, Bytes);
  return TRUE;
}

STATIC
BOOLEAN
ReadInventory (
  VOID
  )
{
  VOID                  *Hob;
  A05_MEMORY_RANGE       *Spare;
  A05_MEMORY_INVENTORY   *Inventory;
  UINT64                 Level;

  Hob = GetFirstGuidHob (&gA05MemoryInventoryGuid);
  if ((Hob == NULL) || (GET_GUID_HOB_DATA_SIZE (Hob) != sizeof (*Inventory))) {
    return FALSE;
  }
  Inventory = GET_GUID_HOB_DATA (Hob);
  Hob = GetFirstGuidHob (&gA05ReopenRangeGuid);
  if ((Hob == NULL) || (GET_GUID_HOB_DATA_SIZE (Hob) != sizeof (*Spare))) {
    return FALSE;
  }
  Spare = GET_GUID_HOB_DATA (Hob);
  if ((Inventory->PoolSize != SIZE_64MB) || (Inventory->PoolBase < 0x4E000000U) ||
      (Inventory->PoolBase > 0x6A000000U) || (Inventory->Banks == 0) ||
      (Inventory->Banks > A05_MAX_RAM_BANKS) || (Inventory->DeclaredBytes > SIZE_16GB) ||
      ((Spare->Size % SIZE_1MB) != 0) ||
      ((Spare->Size != 0) && ((Spare->Base < 0x4E000000U) ||
       (Spare->Base >= Inventory->PoolBase) || (Spare->Size > Inventory->PoolBase - Spare->Base)))) {
    return FALSE;
  }
  Report.Spare = (UINT32)(Spare->Size / SIZE_1MB);
  Report.Base  = (UINT32)Spare->Base;
  Report.Banks = (UINT32)Inventory->Banks;
  Report.Ram   = (UINT32)(Inventory->DeclaredBytes / SIZE_1MB);
  __asm__ __volatile__ ("mrs %0, CurrentEL" : "=r" (Level));
  Report.Level = (UINT32)((Level >> 2) & 3);
  return (Report.Level == 1) || (Report.Level == 2);
}

// The adapter can issue only four types of register writes. No generic
// passthrough, DATA_OUT, DMA, reset, CLKDIV, switch or FIFO clear operation.
STATIC
A05_U32
ReadRegister (
  IN VOID     *Context,
  IN A05_U32  Offset
  )
{
  switch (Offset) {
    case Events:
      Report.LastEvent = MmioRead32 (EVENTS);
      return Report.LastEvent;
    case Fifo:         return MmioRead32 (FIFOCS);
    case Response:     return MmioRead32 (RESP0);
    case AutoResponse: return MmioRead32 (AUTO_RESP);
    case Rx:           return MmioRead32 (RXDATA);
    default:           return MAX_UINT32;
  }
}

STATIC
VOID
WriteRegister (
  IN VOID     *Context,
  IN A05_U32  Offset,
  IN A05_U32  Value
  )
{
  switch (Offset) {
    case Events:
      if ((Value == (CMD_OK | DATA_OK)) || (Value == (CMD_OK | DATA_OK | AUTO_OK))) {
        MmioWrite32 (EVENTS, Value);
      }
      break;
    case Blocks:
      if ((Value > 0) && (Value <= A05_MAX_SECTORS)) {
        MmioWrite32 (BLOCKS, Value);
      }
      break;
    case Argument:
      MmioWrite32 (ARGUMENT, Value);
      break;
    case Command:
      if ((Value == 0x02000888U) || (Value == 0x02000891U) || (Value == 0x22001092U)) {
        MmioWrite32 (COMMAND, Value);
      }
      break;
  }
}

STATIC
int
ReadTime (
  IN VOID      *Context,
  OUT A05_U64  *Value
  )
{
  *Value = GetPerformanceCounter ();
  return 1;
}

static int
attached (
  A05_PIO_READER  *Reader
  )
{
  A05_CARD  *Card;

  Card = Reader->context;
  return Card->Open && !Card->Fast && !Card->Quarantine && Card->GptVerified &&
         Card->Verified && (Card->Failure == NULL) && (Card->SectorCount == A05_SECTORS) &&
         (MmioRead32 (CFG) == FixedConfig) && (MmioRead32 (BUS) == Report.BusConfig) &&
         (MmioRead32 (EVENT_ENABLE) == 0);
}

static int
idle (
  A05_PIO_READER  *Reader
  )
{
  return attached (Reader) && ((MmioRead32 (BUSY) & 3) == 0) &&
         ((MmioRead32 (DMA_STATUS) & BIT0) == 0) && ((MmioRead32 (DMA_CONTROL) & 7) == 0) &&
         ((MmioRead32 (PINS) & BIT16) != 0) && ((MmioRead32 (FIFOCS) & 0x80FF00FFU) == 0);
}

STATIC
BOOLEAN
Receive (
  IN OUT A05_PIO_READER  *Reader,
  IN UINT32              Step,
  IN UINT32              Start,
  IN UINT32              Count
  )
{
  A05_CARD  *Card;
  BOOLEAN   Allowed;
#ifdef A05_MSDC_RESCAN
  UINTN     Offset = 0;
#endif

  Card = Reader->context;
  switch (Step) {
    case 1: Allowed = (Start == 0) && (Count == 1); break; // CMD8, not LBA 0
    case 2: Allowed = (Start == 1) && (Count == 1); break;
    case 3: Allowed = (Start == 2) && (Count == 32); break;
#ifdef A05_MSDC_RESCAN
    case 4:
    case 43: Allowed = (Start == WINDOW_LBA) && (Count == A05_MAX_SECTORS); break;
    case 5:
    case 40: Allowed = (Start == LAST_BLOCK) && (Count == 1); break;
    case 6:
    case 7:
      Allowed = (Start == TAIL_START) && (Count == 32) &&
                (Start == Report.TailLba) && (Count == Report.TailSpan);
      Offset = (Step == 7) ? SIZE_16KB : 0;
      break;
    case 41: Allowed = (Start == 1) && (Count == 1); break;
    case 42: Allowed = (Start == 2) && (Count == 32); break;
    default:
      Allowed = (Step >= 8) && (Step <= 39) && (Count == 1) &&
                (Start == TAIL_START + (39 - Step)) &&
                (Report.TailLba == TAIL_START) && (Report.TailSpan == 32);
      if (Allowed) {
        Offset = SIZE_32KB + (39 - Step) * SECTOR_BYTES;
      }
      break;
#else
#ifdef A05_MSDC_TAIL
    case 4: Allowed = (Start == WINDOW_LBA) && (Count == A05_MAX_SECTORS); break;
    case 5:
    case 8: Allowed = (Start == LAST_BLOCK) && (Count == 1); break;
    case 6:
    case 7: Allowed = (Start >= TAIL_START) && (Start < LAST_BLOCK) && (Start == Report.TailLba) &&
                      (Count == Report.TailSpan) && (Count <= LAST_BLOCK - Start); break;
#else
    case 4: Allowed = (Start == LAST_BLOCK) && (Count == 1); break;
    case 5: Allowed = (Start >= TAIL_START) && (Start < LAST_BLOCK) &&
                      (Count == Report.TailSpan) && (Count <= LAST_BLOCK - Start); break;
    case 6: Allowed = (Start == WINDOW_LBA) && (Count == A05_MAX_SECTORS); break;
#endif
    default: Allowed = FALSE; break;
#endif
  }
  if (!Allowed || (Step != Report.Stage + 1) || (Count == 0) || (Count > A05_MAX_SECTORS) ||
      (Reader->fault != 0)) {
    return Reject (Card, "PIO RANGE");
  }
#ifdef A05_MSDC_RESCAN
  if (Offset > sizeof (Reader->scratch) - Count * SECTOR_BYTES) {
    return Reject (Card, "PIO RANGE");
  }
  Report.Stage = Step;
  Report.Fault = pull (Reader, Step == 1, Start, Count, Reader->scratch + Offset);
#else
  Report.Stage = Step;
  Report.Fault = pull (Reader, Step == 1, Start, Count, Reader->scratch);
#endif
  if (Report.Fault != A05_OK) {
    return Reject (Card, "PIO TRANSFER");
  }
  return TRUE;
}

#ifdef A05_QEMU_SCSI
// Separate the decoder's destination from the controller's staging buffer.
STATIC A05_WINDOW  Probe;
STATIC_ASSERT (A05_PROBE_LBA == WINDOW_LBA, "Different sample locations");

UINT32
A05VerifiedScsiReads (
  VOID
  )
{
  return Probe.verified;
}

STATIC
int
FetchWindow (
  A05_PIO_READER  *Reader,
  A05_U32         Step,
  A05_U32         Start,
  A05_U32         Count
  )
{
  return Receive (Reader, Step, Start, Count);
}

STATIC
BOOLEAN
CheckScsi (
  IN OUT A05_CARD        *Card,
  IN OUT A05_PIO_READER  *Reader,
  IN UINT32              Step,
  IN CONST UINT8         *Snapshot
  )
{
  if (!A05CheckWindow (&Probe, Reader, Snapshot, Step, FetchWindow)) {
    if (Card->Failure == NULL) {
      return Reject (Card, Probe.mismatch ? "SAMPLE CHANGED" : "SCSI PROBE");
    }
    return FALSE;
  }
  return TRUE;
}
#endif

#ifdef A05_MSDC_RESCAN
STATIC
VOID
Poison (
  OUT UINT8       *Data,
  IN CONST UINT8  *Expected,
  IN UINTN        Bytes
  )
{
  UINTN  Index;

  for (Index = 0; Index < Bytes; Index++) {
    Data[Index] = (UINT8)~Expected[Index];
  }
}

STATIC
BOOLEAN
Rescan (
  IN OUT A05_CARD        *Card,
  IN OUT A05_PIO_READER  *Reader,
  IN CONST UINT8         *Snapshot
  )
{
  CONST UINT8  *First;
  CONST UINT8  *Last;
  UINT8        *Data;
  UINT32       Fields;
  UINT32       Step;

  First = (CONST UINT8 *)Primary;
  Data  = Reader->scratch;
  if (!Receive (Reader, 5, LAST_BLOCK, 1) ||
      !A05TailHeader (First, Data, &Report.TailLba, &Report.TailSpan, Card)) {
    return FALSE;
  }
  Last = A05TailSaved (&Fields);
  if ((Last == NULL) || (Report.TailLba != TAIL_START) || (Report.TailSpan != 32) ||
      !A05RescanBegin (First, Last, Fields)) {
    return Reject (Card, "SCAN PROFILE");
  }
  // These are three scheduled observations. A transport error in ANY
  // observation is terminal. No command is retried on error.
  SetMem (Data, SIZE_16KB, 0xA5);
  if (!Receive (Reader, 6, TAIL_START, 32)) {
    return FALSE;
  }
  Poison (Data + SIZE_16KB, Data, SIZE_16KB);
  if (!Receive (Reader, 7, TAIL_START, 32)) {
    return FALSE;
  }
  Poison (Data + SIZE_32KB, Data, SIZE_16KB);
  for (Step = 8; Step <= 39; Step++) {
    if (!Receive (Reader, Step, TAIL_START + (39 - Step), 1)) {
      return FALSE;
    }
  }
#ifdef A05_QEMU_CROSSCHECK
  if (!A05CrossCompare (&Cross, Data, 3U * SIZE_16KB)) {
    return Reject (Card, "CROSS STATE");
  }
#endif
  if (!A05RescanInspect (First, Last, Data)) {
    return Reject (Card, "CRC ENGINE");
  }
  Poison (Data, Last, SECTOR_BYTES);
  if (!Receive (Reader, 40, LAST_BLOCK, 1)) {
    return FALSE;
  }
  if (CompareMem (Data, Last, SECTOR_BYTES) != 0) {
    return Reject (Card, "HEADER CHANGED");
  }
  Poison (Data, First, SECTOR_BYTES);
  if (!Receive (Reader, 41, 1, 1)) {
    return FALSE;
  }
  if (CompareMem (Data, First, SECTOR_BYTES) != 0) {
    return Reject (Card, "PRIMARY CHANGED");
  }
  Poison (Data, First + SECTOR_BYTES, SIZE_16KB);
  if (!Receive (Reader, 42, 2, 32)) {
    return FALSE;
  }
  if (CompareMem (Data, First + SECTOR_BYTES, SIZE_16KB) != 0) {
    return Reject (Card, "ARRAY CHANGED");
  }
  Poison (Data, Snapshot, A05_MAX_BYTES);
#ifdef A05_QEMU_SCSI
  if (!CheckScsi (Card, Reader, 43, Snapshot)) {
#else
  if (!Receive (Reader, 43, WINDOW_LBA, A05_MAX_SECTORS)) {
#endif
    return FALSE;
  }
  if (CompareMem (Data, Snapshot, A05_MAX_BYTES) != 0) {
    return Reject (Card, "SAMPLE CHANGED");
  }
  A05RescanConfirmed ();
  return TRUE;
}
#elif defined (A05_MSDC_TAIL)
STATIC
BOOLEAN
AuditTail (
  IN OUT A05_CARD        *Card,
  IN OUT A05_PIO_READER  *Reader
  )
{
  CONST UINT8  *First;
  UINT8        *Data;

  First = (CONST UINT8 *)Primary;
  Data  = Reader->scratch;
  if (!Receive (Reader, 5, LAST_BLOCK, 1) ||
      !A05TailHeader (First, Data, &Report.TailLba, &Report.TailSpan, Card) ||
      !Receive (Reader, 6, Report.TailLba, Report.TailSpan) ||
      !A05TailEntries (First, Data, Card)) {
    return FALSE;
  }
  // Repeat the table and header in reverse order, including sector padding.
  // Start with different scratch contents to make an incomplete read visible.
  SetMem (Data, Report.TailSpan * SECTOR_BYTES, 0xA5);
  if (!Receive (Reader, 7, Report.TailLba, Report.TailSpan) ||
      !A05TailRepeat (Data, FALSE, Card)) {
    return FALSE;
  }
  SetMem (Data, SECTOR_BYTES, 0x5A);
  return Receive (Reader, 8, LAST_BLOCK, 1) && A05TailRepeat (Data, TRUE, Card);
}
#else
STATIC
BOOLEAN
CompareBackup (
  IN OUT A05_CARD        *Card,
  IN OUT A05_PIO_READER  *Reader
  )
{
  CONST EFI_PARTITION_TABLE_HEADER  *First;
  EFI_PARTITION_TABLE_HEADER        *Last;
  UINT32                            Size;
  UINT32                            Crc;
  UINT32                            Bytes;
  UINT32                            Start;

  First = (CONST EFI_PARTITION_TABLE_HEADER *)Primary;
  Bytes = Report.Count * 128U;
  if (!Receive (Reader, 4, LAST_BLOCK, 1)) {
    return FALSE;
  }
  Last = (EFI_PARTITION_TABLE_HEADER *)Reader->scratch;
  if (Last->Header.Signature != EFI_PTAB_HEADER_ID) {
    return Reject (Card, "TAIL SIGNATURE");
  }
  Size = Last->Header.HeaderSize;
  if (((Size != HEADER_SIZE) && (Size != SECTOR_BYTES)) ||
      (Last->Header.Revision != First->Header.Revision) || (Last->Header.Reserved != 0) ||
      !IsZeroBuffer (Reader->scratch + HEADER_SIZE, SECTOR_BYTES - HEADER_SIZE)) {
    return Reject (Card, "TAIL HEADER");
  }
  Report.TailSize = Size;
  Crc = Last->Header.CRC32;
  Last->Header.CRC32 = 0;
  if (CalculateCrc32 (Last, Size) != Crc) {
    return Reject (Card, "TAIL CRC");
  }
  if ((Last->MyLBA != LAST_BLOCK) || (Last->AlternateLBA != 1) ||
      (First->LastUsableLBA >= TAIL_START) ||
      (Last->FirstUsableLBA != First->FirstUsableLBA) ||
      (Last->LastUsableLBA != First->LastUsableLBA) ||
      !CompareGuid (&Last->DiskGUID, &First->DiskGUID) ||
      (Last->NumberOfPartitionEntries != Report.Count) ||
      (Last->SizeOfPartitionEntry != 128) ||
      (Last->PartitionEntryArrayCRC32 != First->PartitionEntryArrayCRC32)) {
    return Reject (Card, "TAIL GEOMETRY");
  }
  Report.TailSpan = (Bytes + SECTOR_BYTES - 1) / SECTOR_BYTES;
  if ((Last->PartitionEntryLBA < TAIL_START) ||
      (Last->PartitionEntryLBA > LAST_BLOCK - Report.TailSpan)) {
    return Reject (Card, "TAIL RANGE");
  }
  Start = (UINT32)Last->PartitionEntryLBA;
  if (!Receive (Reader, 5, Start, Report.TailSpan)) {
    return FALSE;
  }
  if ((CalculateCrc32 (Reader->scratch, Bytes) != First->PartitionEntryArrayCRC32) ||
      (CompareMem (Reader->scratch, (CONST UINT8 *)Primary + SECTOR_BYTES, Bytes) != 0)) {
    return Reject (Card, "TAIL ARRAY");
  }
  return TRUE;
}

#endif

STATIC
BOOLEAN
CaptureHost (
  IN BOOLEAN  First
  )
{
  UINT32  Io;
  UINT32  Bits[3];
  UINTN   Index;

  // Passive snapshots within the very same qualified MSDC0 page.
  Io = MmioRead32 (A05_MSDC0_BASE + 0x04);
  for (Index = 0; Index < ARRAY_SIZE (Bits); Index++) {
    Bits[Index] = MmioRead32 (A05_MSDC0_BASE + 0xB0 + Index * 4);
  }
  if (First) {
    Report.BusConfig  = MmioRead32 (BUS);
    Report.Interrupts = MmioRead32 (EVENT_ENABLE);
    Report.IoControl  = Io;
    CopyMem (Report.Patch, Bits, sizeof (Bits));
    return TRUE;
  }
  return (Report.BusConfig == MmioRead32 (BUS)) &&
         (Report.Interrupts == MmioRead32 (EVENT_ENABLE)) &&
         (Report.IoControl == Io) && (CompareMem (Report.Patch, Bits, sizeof (Bits)) == 0);
}

BOOLEAN
A05Reopen (
  IN OUT A05_CARD  *Card,
  IN OUT UINT8     *Buffer,
  IN CONST UINT8   *Snapshot
  )
{
  A05_PIO_READER  *Reader;
  UINT8           *Data;
  UINTN           Index;

  if (!Card->Fast || !Card->Verified || !Card->GptVerified || Card->Quarantine ||
      (Card->Failure != NULL) || (Snapshot == NULL) || (Buffer == NULL) ||
      (Report.Count < 50) || (Report.Count > 128)) {
    return Reject (Card, "REOPEN STATE");
  }
#ifdef A05_QEMU_CROSSCHECK
  if (!CrossCapture (Card, Buffer)) {
    return FALSE;
  }
#endif
  A05Show (1, "CHECK HANDOFF");
  A05DmaClose (Card);
  if (Card->Fast || Card->Quarantine || (Card->Failure != NULL)) {
    return FALSE;
  }

  // Reclaim the old DMA area only after all ownership checks passed.
  Reader = (A05_PIO_READER *)Buffer;
  ZeroMem (Reader, sizeof (*Reader));
  Reader->context   = Card;
  Reader->read      = ReadRegister;
  Reader->write     = WriteRegister;
  Reader->time      = ReadTime;
  Reader->frequency = Card->Frequency;
  Data = Reader->scratch;
  if (!ReadInventory ()) {
    return Reject (Card, "RAM HOB");
  }
  CaptureHost (TRUE);
  Report.LastEvent = MmioRead32 (EVENTS);
  if ((Card->FirstConfig != 0x02200199U) || (ACTIVE_CONFIG (Card) != FixedConfig) ||
      (Card->SectorCount != A05_SECTORS) || (Card->TimingByte != 1) ||
      (Card->DeviceType != 0x57) || (Card->Revision != 8) ||
      ((Report.BusConfig & (BIT16 | BIT17)) != BIT17) || (Report.Interrupts != 0) ||
      (Report.LastEvent != 0) || ((MmioRead32 (DMA_CONTROL) & 7) != 0) ||
      ((MmioRead32 (DMA_STATUS) & 1) != 0) || ((MmioRead32 (BUSY) & 3) != 0) ||
      ((MmioRead32 (PINS) & BIT16) == 0) || ((MmioRead32 (FIFOCS) & 0x80FF00FFU) != 0) ||
      (MmioRead32 (CFG) != (FixedConfig & ~PIO))) {
    return Reject (Card, "HANDOFF STATE");
  }
  // Firmware hands over the previously proven PIO mode, CKPDN still on.
  MmioWrite32 (CFG, ACTIVE_CONFIG (Card));
  if (!idle (Reader) || !CaptureHost (FALSE)) {
    return Reject (Card, "HANDOFF PIO");
  }
  if (!Receive (Reader, 1, 0, 1)) {
    return FALSE;
  }
  if (Data[15] || Data[30] || Data[61] || (Data[179] & 7U) ||
      (Data[185] != Card->TimingByte) || (Data[192] != Card->Revision) ||
      (Data[196] != Card->DeviceType) || (Data[248] != Card->SwitchTime) ||
      (ReadUnaligned32 ((CONST UINT32 *)(Data + 212)) != Card->SectorCount)) {
    return Reject (Card, "CARD CHANGED");
  }
  if (!Receive (Reader, 2, 1, 1)) {
    return FALSE;
  }
  if (CompareMem (Data, Primary, SECTOR_BYTES) != 0) {
    return Reject (Card, "PRIMARY CHANGED");
  }
  if (!Receive (Reader, 3, 2, 32)) {
    return FALSE;
  }
  if (CompareMem (Data, (CONST UINT8 *)Primary + SECTOR_BYTES, Report.Count * 128U) != 0) {
    return Reject (Card, "ARRAY CHANGED");
  }
#ifdef A05_MSDC_RESCAN
  // Preserve all 32 sectors including undeclared padding for the final
  // stability check. Only Report.Count entries belong to the primary.
  CopyMem ((UINT8 *)Primary + SECTOR_BYTES, Data, SIZE_16KB);
#elif !defined (A05_MSDC_TAIL)
  if (!CompareBackup (Card, Reader)) {
    return FALSE;
  }
#endif

  // Poison every byte before the 64 KiB transfer. Any short read
  // or mismatch keeps the profile from reporting a successful handoff.
  for (Index = 0; Index < A05_MAX_BYTES; Index++) {
    Data[Index] = (UINT8)~Snapshot[Index];
  }
#ifdef A05_QEMU_SCSI
  if (!CheckScsi (Card, Reader, SAMPLE_STEP, Snapshot)) {
#else
  if (!Receive (Reader, SAMPLE_STEP, WINDOW_LBA, A05_MAX_SECTORS)) {
#endif
    return FALSE;
  }
  if (CompareMem (Data, Snapshot, A05_MAX_BYTES) != 0) {
    return Reject (Card, "SAMPLE CHANGED");
  }
#ifdef A05_MSDC_RESCAN
  Report.DataMatch = TRUE;
  if (!Rescan (Card, Reader, Snapshot)) {
    return FALSE;
  }
#elif defined (A05_MSDC_TAIL)
  Report.DataMatch = TRUE;
  if (!AuditTail (Card, Reader)) {
    return FALSE;
  }
#endif
  if (!idle (Reader) || !CaptureHost (FALSE) || (MmioRead32 (EVENTS) != 0)) {
    return Reject (Card, "FINAL STATE");
  }
#ifdef A05_MSDC_RESCAN
  return A05RescanResult (Card);
#elif defined (A05_MSDC_TAIL)
  return A05TailResult (Card);
#else
  return TRUE;
#endif
}

BOOLEAN
A05ShowReopen (
  IN CONST A05_CARD  *Card
  )
{
#ifdef A05_MSDC_TAIL
  if (Report.Level != 0) {
    A05TailShow (Card, (CONST UINT8 *)Primary, Report.Stage, Report.Fault, Report.DataMatch);
  }
#ifdef A05_QEMU_SCSI
  ZeroMem (&Probe, sizeof (Probe));
#endif
#ifdef A05_QEMU_CROSSCHECK
  ZeroMem (&Cross, sizeof (Cross));
#endif
  ZeroMem (Primary, sizeof (Primary));
  return Report.Level != 0;
#else
  CHAR8    Line[64];
  BOOLEAN  Passed;

  ZeroMem (Primary, sizeof (Primary));
  if (Report.Level == 0) {
    return FALSE;
  }
  Passed = (Report.Stage == 6) && (Report.Fault == 0) && (Card->Failure == NULL) &&
           Card->Restored && !Card->Quarantine;
  AsciiSPrint (Line, sizeof (Line), "A05P16 %a R%u F%u BACK%u EL%u N%u Z%u",
               Passed ? "OK" : "STOP", Report.Stage, Report.Fault,
               (UINT32)Card->Restored, Report.Level, Report.Count, Report.TailSize);
  A05Show (0, Line);
  AsciiSPrint (Line, sizeof (Line), "S%08X E%08X I%08X T%08X",
               Report.BusConfig, Report.Interrupts, Report.IoControl, Report.LastEvent);
  A05Show (1, Line);
  AsciiSPrint (Line, sizeof (Line), "P%08X %08X %08X B%u M%u W%u A%08X",
               Report.Patch[0], Report.Patch[1], Report.Patch[2],
               Report.Banks, Report.Ram, Report.Spare, Report.Base);
  A05Show (2, Line);
  A05Show (3, Passed ? "DMA TO PIO 64K OK GPT BOTH OK READ ONLY" :
           ((Card->Failure != NULL) ? Card->Failure : "RESTORE INCOMPLETE"));
  return TRUE;
#endif
}
