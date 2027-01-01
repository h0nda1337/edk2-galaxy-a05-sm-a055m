// A05 MSDC0. Inherit a selected 8-bit eMMC from LK. Polled reads only.
// Register references and the distinction between card and host writes
// are documented in docs/emmc.md.
#include "Msdc.h"
#ifdef A05_QEMU_CROSSCHECK
#include "Crosscheck.h"
#include <Library/CacheMaintenanceLib.h>
#endif
#include <IndustryStandard/Emmc.h>
#include <Library/BaseLib.h>
#include <Library/IoLib.h>
#include <Library/TimerLib.h>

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
  BOOLEAN Fast;

#ifdef A05_MSDC_DMA
  Fast = Card->Fast;
#else
  Fast = FALSE;
#endif

  if (!Card->Open || (Card->Failure != NULL) || (Data == NULL) || (((UINTN)Data & 3) != 0) ||
      (Count == 0) || (Count > MAX_READ_SECTORS) || (Identify && ((Start != 0) || (Count != 1))) ||
      !Idle () || (((MmioRead32 (CFG) & PIO) == 0) != Fast)) {
    return Stop (Card, "HOST BUSY");
  }

#ifdef A05_MSDC_CLOCK
  Card->LastConfig = MmioRead32 (CFG);
  if (Card->LastConfig != ((ACTIVE_CONFIG (Card) & ~PIO) | (Fast ? 0U : PIO))) {
    return Stop (Card, "HOST CONFIG CHANGED");
  }
#endif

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
#ifdef A05_MSDC_DMA
  if (Fast && !A05DmaPrepare (Card, Data, Remaining)) {
    return FALSE;
  }
#endif
  Begin     = GetPerformanceCounter ();
  Limit     = Card->Frequency / (Count > 1 ? 2 : 10);
#ifdef A05_MSDC_CLOCK
  Card->LastCommand  = Raw & 63;
  Card->LastResponse = 0;
#endif
  MmioWrite32 (BLOCKS, Count);
  MmioWrite32 (ARGUMENT, Start);
  MmioWrite32 (COMMAND, Raw);

  // A timer bounds device latency. The iteration limit is independent
  // of the counter, so a stopped counter cannot spin forever.
  for (Polls = 0; Polls < 4000000; Polls++) {
    Event = MmioRead32 (EVENTS);
#ifdef A05_MSDC_CLOCK
    Card->LastEvents = Event;
#endif
    if ((Event & (CRC_ERRORS | TIMEOUTS | HOST_ERRORS)) != 0) {
      return Stop (Card, (Event & TIMEOUTS) ? "TIMEOUT" : "CRC OR HOST");
    }

    Event &= TRANSFER;
    if ((Event & CMD_OK) && !(Seen & CMD_OK)) {
      UINT32  Response;

      Response = MmioRead32 (RESP0);
#ifdef A05_MSDC_CLOCK
      Card->LastResponse = Response;
#endif
      if (!TransferResponse (Response)) {
        return Stop (Card, "CARD R1");
      }
    }

    if ((Event & AUTO_OK) && !(Seen & AUTO_OK)) {
      if ((Count == 1) || !TransferResponse (MmioRead32 (AUTO_RESP))) {
        return Stop (Card, "AUTO R1");
      }
    }

    Seen |= Event;
#ifdef A05_MSDC_DMA
    if (Fast) {
      if (Seen & DATA_OK) {
        return Stop (Card, "DMA EARLY");
      }
      // No engine start until both card responses have been checked.
      if ((Seen & (CMD_OK | AUTO_OK)) == (CMD_OK | AUTO_OK)) {
        return A05DmaPull (Card, Data, Remaining, Begin);
      }
      if (GetPerformanceCounter () - Begin >= Limit) {
        return Stop (Card, "DEADLINE");
      }
      continue;
    }
#endif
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
#ifdef A05_MSDC_CLOCK
  if (!A05InspectClock (Card, &Config)) {
    return FALSE;
  }
#else
  if (((Config & (BIT0 | BIT2 | BIT7)) != (BIT0 | BIT7)) || ((Config & BIT1) == 0)) {
    return Stop (Card, "HOST CLOCK OR MODE");
  }
#endif
  if ((MmioRead32 (EVENT_ENABLE) & BIT28) != 0) {
    return Stop (Card, "HOST QUEUE");
  }
  if ((MmioRead32 (BUS) & (BIT16 | BIT17)) != BIT17) {
    return Stop (Card, "HOST WIDTH");
  }
  if (!Idle ()) {
    if ((MmioRead32 (DMA_STATUS) & BIT0) != 0) {
      return Stop (Card, "HOST DMA BUSY");
    }
    if ((MmioRead32 (PINS) & BIT16) == 0) {
      return Stop (Card, "HOST DAT0 LOW");
    }
    return Stop (Card, (MmioRead32 (BUSY) & 3) ? "HOST BUSY" : "HOST FIFO");
  }

  Card->OriginalConfig = Config;
  Card->OriginalBlocks = MmioRead32 (BLOCKS);
#ifdef A05_MSDC_CLOCK
  // All host width, queue, engine, DAT0 and FIFO tests must pass first.
  if (!A05EnableClock (Card)) {
    return FALSE;
  }
  Config = ACTIVE_CONFIG (Card);
#endif
  if ((Config & PIO) == 0) {
    MmioWrite32 (CFG, Config | PIO);
  }
  Card->Open = TRUE;
  if (!Fetch (Card, 0, 1, &Ext, TRUE)) {
    return FALSE;
  }

  Card->SectorCount = ReadUnaligned32 ((CONST UINT32 *)Ext.Csd.SecCount);
  Card->Timing      = Ext.Csd.HsTiming & 0x0F;
#ifdef A05_MSDC_GPT
  Card->DeviceType = Ext.Csd.DeviceType;
#endif
#ifdef A05_MSDC_OBSERVE
  Card->TimingByte = Ext.Csd.HsTiming;
  Card->Revision   = Ext.Csd.ExtCsdRev;
  Card->SwitchTime = Ext.Csd.GenericCmd6Time;
#endif
  // EXT_CSD[15] is CMDQ_MODE_EN in eMMC 5.1.
  if ((Ext.Csd.ExtCsdRev < 7) || (Ext.Csd.ExtCsdRev > 8)) {
    return Stop (Card, "EXT CSD VERSION");
  }
  if ((Ext.Csd.PartitionConfig & 7) != 0) {
    return Stop (Card, "EXT CSD AREA");
  }
  if (((Ext.Csd.Reserved[15] & 1) != 0) || (Ext.Csd.ModeConfig != 0) || (Card->Timing > 3)) {
    return Stop (Card, "EXT CSD MODE");
  }
  if ((Ext.Csd.DataSectorSize != 0) || (Card->SectorCount < USERDATA_LBA + 34)) {
    return Stop (Card, "EXT CSD SIZE");
  }

  return TRUE;
}

#ifdef A05_QEMU_CROSSCHECK
// Separate entry point. A05ReadSectors and its block protocol keep the
// original allowlist even in this fixture. The 32-sector extent is fixed.
int
A05CrossReadPage (
  void     *Context,
  A05_U32  Part,
  A05_U8   *Page
  )
{
  A05_CARD  *Card;

  Card = (A05_CARD *)Context;
  if ((Card == NULL) || (Page == NULL) || (Part >= 4) || (((UINTN)Page & (SIZE_4KB - 1)) != 0)) {
    return 0;
  }
  if (!Card->Open || !Card->Fast || Card->Quarantine || !Card->GptVerified ||
      !Card->Verified || (Card->Failure != NULL) || (Card->SectorCount != A05_SECTORS) ||
      (Card->LayoutVariant != 1) || (Card->HeaderBytes != SECTOR_BYTES)) {
    return 0;
  }
  // This is always the first page in the private verified DMA allocation.
  WriteBackInvalidateDataCacheRange (Page, A05_CROSS_PAGE);
  return Fetch (Card, A05_CROSS_LBA + Part * 8U, 8U, Page, FALSE);
}
#endif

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

#ifdef A05_MSDC_DMA
  if (Card->Fast) {
    // Limit each DMA transaction to 512 KiB. A 1 MiB ReadBlocks call
    // times both halves, including setup, stop and cache maintenance.
    if (!Sample || (Data == NULL) ||
        ((Blocks != 8) && (Blocks != 256) && (Blocks != MAX_READ_SECTORS))) {
      return Stop (Card, "DMA RANGE");
    }
    if (Blocks == MAX_READ_SECTORS) {
#ifdef A05_MSDC_OVERLAP
      BOOLEAN  Complete;

      Complete = Fetch (Card, Start, 1024, Data, FALSE) &&
                 Fetch (Card, Start + 1024, 1024, (UINT8 *)Data + SIZE_512KB, FALSE);
      // Also cover an already finished second transfer, a failed command
      // before START, or a transport error before the first status poll.
      A05FinishPair (Card);
      return Complete;
#else
      return Fetch (Card, Start, 1024, Data, FALSE) &&
             Fetch (Card, Start + 1024, 1024, (UINT8 *)Data + SIZE_512KB, FALSE);
#endif
    }
  }
#endif

  return Fetch (Card, Start, Blocks, Data, FALSE);
}

VOID
A05CardClose (
  IN OUT A05_CARD  *Card
  )
{
#ifdef A05_MSDC_DMA
#ifdef A05_MSDC_REOPEN
  // A failed ownership check during handoff already quarantined the
  // descriptor arena. Do not close it twice or overwrite the first error.
  if (Card->Quarantine) {
    Card->Open = FALSE;
    return;
  }
#endif
  if (Card->Fast) {
    A05DmaClose (Card);
    if (Card->Quarantine) {
      Card->Open = FALSE;
      return;
    }
  }
#endif
#ifdef A05_MSDC_CLOCK
  if ((Card->Open || Card->ClockTouched) && Idle ()) {
    A05RestoreHost (Card);
  } else if (Card->Open && (Card->Failure == NULL)) {
    Card->Failure = "HOST CLOSE BUSY";
  }
#else
  if (Card->Open && Idle ()) {
    MmioWrite32 (BLOCKS, Card->OriginalBlocks);
    if (MmioRead32 (CFG) != Card->OriginalConfig) {
      MmioWrite32 (CFG, Card->OriginalConfig);
    }
  }
#endif

  Card->Open = FALSE;
}
