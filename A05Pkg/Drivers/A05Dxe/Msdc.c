// A05 MSDC0. Inherit a selected 8-bit eMMC from LK. Polled reads only.
// Register references and the distinction between card and host writes
// are documented in docs/almacenamiento.md.
#include "ReadTest.h"
#include <IndustryStandard/Emmc.h>
#include <Library/BaseLib.h>
#include <Library/IoLib.h>
#include <Library/TimerLib.h>

#define CFG          (A05_MSDC0_BASE + 0x00)
#define PINS         (A05_MSDC0_BASE + 0x08)
#define EVENTS       (A05_MSDC0_BASE + 0x0C)
#define EVENT_ENABLE (A05_MSDC0_BASE + 0x10)
#define FIFOCS       (A05_MSDC0_BASE + 0x14)
#define RXDATA       (A05_MSDC0_BASE + 0x1C)
#define BUS          (A05_MSDC0_BASE + 0x30)
#define COMMAND      (A05_MSDC0_BASE + 0x34)
#define ARGUMENT     (A05_MSDC0_BASE + 0x38)
#define BUSY         (A05_MSDC0_BASE + 0x3C)
#define RESP0        (A05_MSDC0_BASE + 0x40)
#define BLOCKS       (A05_MSDC0_BASE + 0x50)
#define AUTO_RESP    (A05_MSDC0_BASE + 0x80)
#define DMA_STATUS   (A05_MSDC0_BASE + 0x9C)

#define PIO          BIT3
#define AUTO_OK      BIT3
#define CMD_OK       BIT8
#define DATA_OK      BIT12
#define TIMEOUTS     (BIT4 | BIT9 | BIT14)
#define CRC_ERRORS   (BIT5 | BIT10 | BIT15)
#define TRANSFER     (CMD_OK | DATA_OK | AUTO_OK | TIMEOUTS | CRC_ERRORS)
#define HOST_ERRORS  (BIT28 | BIT19 | BIT18 | BIT17)
#define R1_ERRORS    0xFFFFA080U

STATIC_ASSERT (sizeof (EMMC_EXT_CSD) == SECTOR_BYTES, "Invalid EXT_CSD layout");
STATIC_ASSERT (OFFSET_OF (EMMC_EXT_CSD, SecCount) == 212, "Bad eMMC capacity offset");

STATIC
BOOLEAN
TransferResponse (
  IN UINT32  Status
  )
{
  // Only accept a selected card in TRAN. A zero response, a locked
  // card and a pending switch error must also stop the diagnostic.
  return ((Status & R1_ERRORS) == 0) && (((Status >> 9) & 15U) == 4);
}

STATIC
BOOLEAN
Idle (
  VOID
  )
{
  return ((MmioRead32 (BUSY) & (BIT0 | BIT1)) == 0) &&
         ((MmioRead32 (DMA_STATUS) & BIT0) == 0) &&
         ((MmioRead32 (PINS) & BIT16) != 0) &&
         ((MmioRead32 (FIFOCS) & 0x80FF00FFU) == 0);
}

STATIC
BOOLEAN
Stop (
  IN OUT A05_CARD     *Card,
  IN CONST CHAR8      *Reason
  )
{
  Card->Failure = Reason;
  return FALSE;
}

STATIC
BOOLEAN
Fetch (
  IN OUT A05_CARD  *Card,
  IN UINT32        Start,
  IN UINT32        Count,
  OUT VOID         *Data,
  IN BOOLEAN       Identify
  )
{
  UINT32  Raw;
  UINT32  Seen;
  UINT32  Wanted;
  UINT32  Remaining;
  UINT32  Available;
  UINT32  Event;
  UINT32  *Next;
  UINT64  Begin;
  UINT64  Limit;
  UINTN   Polls;

  if (!Card->Open || (Card->Failure != NULL) || (Data == NULL) || (((UINTN)Data & 3) != 0) ||
      (Count == 0) || (Count > MAX_READ_SECTORS) || (Identify && ((Start != 0) || (Count != 1))) ||
      !Idle () || ((MmioRead32 (CFG) & PIO) == 0)) {
    return Stop (Card, "HOST BUSY");
  }

  // No caller-supplied command and no write bit. AutoCMD23 gives CMD18
  // a finite block count and requires a separate successful response.
  Raw = (SECTOR_BYTES << 16) | BIT7;
  Wanted = CMD_OK | DATA_OK;
  if (Count == 1) {
    Raw |= BIT11 | (Identify ? EMMC_SEND_EXT_CSD : EMMC_READ_SINGLE_BLOCK);
  } else {
    Raw    |= BIT12 | BIT29 | EMMC_READ_MULTIPLE_BLOCK;
    Wanted |= AUTO_OK;
  }

  Event = MmioRead32 (EVENTS);
  if ((Event & (HOST_ERRORS | CRC_ERRORS | TIMEOUTS)) != 0) {
    return Stop (Card, "PRIOR ERROR");
  }

  if (Event & TRANSFER) {
    MmioWrite32 (EVENTS, Event & TRANSFER);
  }
  if ((MmioRead32 (EVENTS) & TRANSFER) != 0) {
    return Stop (Card, "STALE EVENT");
  }

  Seen      = 0;
  Remaining = Count * SECTOR_BYTES;
  Next      = Data;
  Begin     = GetPerformanceCounter ();
  Limit     = Card->Frequency / (Count > 1 ? 2 : 10);
  MmioWrite32 (BLOCKS, Count);
  MmioWrite32 (ARGUMENT, Start);
  MmioWrite32 (COMMAND, Raw);

  // A timer bounds device latency. The iteration limit is independent
  // of the counter, so a stopped counter cannot spin forever.
  for (Polls = 0; Polls < 4000000; Polls++) {
    Event = MmioRead32 (EVENTS);
    if ((Event & (CRC_ERRORS | TIMEOUTS | HOST_ERRORS)) != 0) {
      return Stop (Card, (Event & TIMEOUTS) ? "TIMEOUT" : "CRC OR HOST");
    }

    Event &= TRANSFER;
    if ((Event & CMD_OK) && !(Seen & CMD_OK)) {
      if (!TransferResponse (MmioRead32 (RESP0))) {
        return Stop (Card, "CARD R1");
      }
    }

    if ((Event & AUTO_OK) && !(Seen & AUTO_OK)) {
      if ((Count == 1) || !TransferResponse (MmioRead32 (AUTO_RESP))) {
        return Stop (Card, "AUTO R1");
      }
    }

    Seen |= Event;
    if ((Remaining != 0) && (Seen & CMD_OK)) {
      Available = MmioRead32 (FIFOCS) & 0xFF;
      if ((Available > 128) || (Available > Remaining)) {
        return Stop (Card, "FIFO SIZE");
      }

      // Wait for complete words and drain the FIFO in batches. Device
      // reads stay ordered, with no DMA mapping or DMA descriptor.
      if (Available >= 32 || (Available == Remaining)) {
        Available &= ~3U;
        Remaining -= Available;
        while (Available != 0) {
          *Next++ = *(volatile UINT32 *)(UINTN)RXDATA;
          Available -= 4;
        }
      }
    }

    if (((Seen & Wanted) == Wanted) && (Remaining == 0) && Idle ()) {
      Event = MmioRead32 (EVENTS);
      if (Event & (CRC_ERRORS | TIMEOUTS | HOST_ERRORS)) {
        return Stop (Card, "LATE ERROR");
      }
      MmioWrite32 (EVENTS, Event & TRANSFER);
      return TRUE;
    }

    if (GetPerformanceCounter () - Begin >= Limit) {
      return Stop (Card, "DEADLINE");
    }
  }

  return Stop (Card, "POLL LIMIT");
}

BOOLEAN
A05CardOpen (
  IN OUT A05_CARD  *Card
  )
{
  union {
    EMMC_EXT_CSD  Csd;
    UINT32        Words[128];
  } Ext;
  UINT32  Config;

  Card->Frequency = GetPerformanceCounterProperties (NULL, NULL);
  if ((Card->Frequency < 1000000) || (Card->Frequency > 1000000000)) {
    return Stop (Card, "COUNTER");
  }

  Config = MmioRead32 (CFG);
  if (((Config & (BIT0 | BIT1 | BIT2 | BIT7)) != (BIT0 | BIT1 | BIT7)) ||
      ((MmioRead32 (EVENT_ENABLE) & BIT28) != 0) ||
      ((MmioRead32 (BUS) & (BIT16 | BIT17)) != BIT17) || !Idle ()) {
    return Stop (Card, "HOST NOT READY");
  }

  Card->OriginalConfig = Config;
  Card->OriginalBlocks = MmioRead32 (BLOCKS);
  if ((Config & PIO) == 0) {
    MmioWrite32 (CFG, Config | PIO);
  }
  Card->Open = TRUE;
  if (!Fetch (Card, 0, 1, &Ext, TRUE)) {
    return FALSE;
  }

  Card->SectorCount = ReadUnaligned32 ((CONST UINT32 *)Ext.Csd.SecCount);
  Card->Timing      = Ext.Csd.HsTiming & 0x0F;
  // EXT_CSD[15] is CMDQ_MODE_EN in eMMC 5.1.
  if ((Ext.Csd.ExtCsdRev < 7) || (Ext.Csd.ExtCsdRev > 8) || (Ext.Csd.DataSectorSize != 0) ||
      ((Ext.Csd.PartitionConfig & 7) != 0) || ((Ext.Csd.Reserved[15] & 1) != 0) ||
      (Ext.Csd.ModeConfig != 0) || (Card->Timing > 3) ||
      (Card->SectorCount < USERDATA_LBA + 34)) {
    return Stop (Card, "EXT CSD");
  }

  return TRUE;
}

BOOLEAN
A05ReadSectors (
  IN OUT A05_CARD  *Card,
  IN UINT32        Start,
  IN UINT32        Blocks,
  OUT VOID         *Data
  )
{
  UINT64  End;
  BOOLEAN Metadata;
  BOOLEAN Geometry;
  BOOLEAN Sample;

  End      = (UINT64)Start + Blocks;
  Metadata = (Start >= 1) && (End <= 34);
  Geometry = Card->GptVerified && (Blocks == 1) &&
             ((Start == SUPER_LBA + 8) || (Start == SUPER_LBA + 16));
  Sample   = Card->Verified && (Start >= WINDOW_LBA) && (End <= WINDOW_LBA + WINDOW_SECTORS);
  if ((!Metadata && !Geometry && !Sample) || (End > Card->SectorCount)) {
    return Stop (Card, "READ RANGE");
  }

  return Fetch (Card, Start, Blocks, Data, FALSE);
}

VOID
A05CardClose (
  IN OUT A05_CARD  *Card
  )
{
  if (Card->Open && Idle ()) {
    MmioWrite32 (BLOCKS, Card->OriginalBlocks);
    if ((Card->OriginalConfig & PIO) == 0) {
      MmioWrite32 (CFG, Card->OriginalConfig);
    }
  }

  Card->Open = FALSE;
}
