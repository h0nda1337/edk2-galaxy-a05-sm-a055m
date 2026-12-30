// A05P8 and A05P9. Keep the inherited source, divider, tuning, width and rails.
// See docs/emmc.md for the stock clock bindings and references.
#include "Msdc.h"
#include <Library/IoLib.h>
#include <Library/PcdLib.h>
#include <Library/PrintLib.h>
#include <Library/TimerLib.h>

#define SD_MMC_MODE      BIT0
#define RESET_ACTIVE     BIT2
#define VOLTAGE_SWITCH   BIT5
#define CLOCK_STABLE     BIT7
#define MAX_CLOCK_POLLS  100000U

STATIC
BOOLEAN
Fail (
  IN OUT A05_CARD  *Card,
  IN CONST CHAR8   *Reason
  )
{
  Card->Failure = Reason;
  return FALSE;
}

STATIC
BOOLEAN
WaitStable (
  IN OUT A05_CARD  *Card,
  IN UINT32        Expected
  )
{
  UINT64  Start;
  UINTN   Index;
  UINT32  Current;

  Start = GetPerformanceCounter ();
  for (Index = 0; Index < MAX_CLOCK_POLLS; Index++) {
    Current = MmioRead32 (CFG);
    Card->LastConfig = Current;
    // CKSTB is the only bit allowed to change during this wait. Never
    // reprogram the divisor or reset a host that fails to settle.
    if (Card->ClockTouched && (Current == Card->OriginalConfig)) {
      return Fail (Card, "HOST CKPDN LOW");
    }
    if (((Expected ^ Current) & ~CLOCK_STABLE) != 0) {
      return Fail (Card, "HOST CONFIG CHANGED");
    }
    if ((Current & CLOCK_STABLE) != 0) {
      return TRUE;
    }
    if (GetPerformanceCounter () - Start >= Card->Frequency / 50) {
      break;
    }
  }
  return Fail (Card, "HOST CKSTB LOW");
}

BOOLEAN
A05InspectClock (
  IN OUT A05_CARD  *Card,
  IN OUT UINT32    *Config
  )
{
  Card->FirstConfig = *Config;
  Card->LastConfig  = *Config;
  Card->Sampled     = TRUE;
  if (!FeaturePcdGet (PcdA05EmmcClock) || (*Config == 0) || (*Config == MAX_UINT32)) {
    return Fail (Card, "HOST CFG INVALID");
  }
  if ((*Config & SD_MMC_MODE) == 0) {
    return Fail (Card, "HOST MODE");
  }
  if ((*Config & RESET_ACTIVE) != 0) {
    return Fail (Card, "HOST RESET");
  }
  if ((*Config & VOLTAGE_SWITCH) != 0) {
    return Fail (Card, "HOST VOLTAGE SWITCH");
  }
  if (!WaitStable (Card, *Config)) {
    return FALSE;
  }
  *Config = Card->LastConfig;
  return TRUE;
}

BOOLEAN
A05EnableClock (
  IN OUT A05_CARD  *Card
  )
{
  UINT32  Expected;

  // A05CardOpen has already verified the queue, bus width and idle state.
  Card->LastEvents = MmioRead32 (EVENTS);
  if ((Card->LastEvents & (HOST_ERRORS | CRC_ERRORS | TIMEOUTS)) != 0) {
    return Fail (Card, "PRIOR ERROR");
  }
  Card->LastConfig = MmioRead32 (CFG);
  if (Card->LastConfig != Card->OriginalConfig) {
    return Fail (Card, "HOST CONFIG CHANGED");
  }
  if ((Card->OriginalConfig & CLOCK_OUTPUT) != 0) {
    return TRUE;
  }

  // Only toggle CKPDN on an otherwise ready, quiet controller. Do not
  // acknowledge an old event in order to qualify the clock transition.
  if (((Card->LastEvents & TRANSFER) != 0) || ((MmioRead32 (DMA_CONTROL) & 7) != 0)) {
    return Fail (Card, "HOST CLOCK BUSY");
  }
  Expected = ACTIVE_CONFIG (Card);
  Card->ClockTouched = TRUE;
  MmioWrite32 (CFG, Expected);
  if (!WaitStable (Card, Expected)) {
    return FALSE;
  }
  // Require a second matching read before PIO. The card has not yet
  // received a command and no transfer register has been programmed.
  Card->LastConfig = MmioRead32 (CFG);
  if (Card->LastConfig != Expected) {
    return Fail (Card, "HOST CLOCK READBACK");
  }
  return TRUE;
}

VOID
A05RestoreHost (
  IN OUT A05_CARD  *Card
  )
{
  UINT32  Current;
  UINT32  Changed;

  Current = MmioRead32 (CFG);
  Changed = Current ^ Card->OriginalConfig;
  // Restore only fields owned by this run. CKSTB is a read-only flag.
  // Do not write through a concurrent mode, reset or divider change.
  if ((Changed & ~(PIO | CLOCK_STABLE | (Card->ClockTouched ? CLOCK_OUTPUT : 0U))) == 0) {
    if (Card->Open) {
      MmioWrite32 (BLOCKS, Card->OriginalBlocks);
    }
    if ((Changed & (CLOCK_OUTPUT | PIO)) != 0) {
      MmioWrite32 (CFG, Current ^ (Changed & (CLOCK_OUTPUT | PIO)));
    }
    Card->Restored = (MmioRead32 (CFG) == Card->OriginalConfig) &&
                     (!Card->Open || (MmioRead32 (BLOCKS) == Card->OriginalBlocks));
  }
  if (!Card->Restored && (Card->Failure == NULL)) {
    Card->Failure = "HOST RESTORE";
  }
}

VOID
A05ReportHost (
  IN CONST A05_CARD  *Card
  )
{
  UINT32  First;
  CHAR8   Text[64];

  First = Card->FirstConfig;
  AsciiSPrint (
    Text, sizeof (Text), "CFG %08X  MODE %u CKPDN %u RST %u CKSTB %u",
    First, First & 1U, (First >> 1) & 1U, (First >> 2) & 1U, (First >> 7) & 1U
    );
  A05Show (2, Text);
  if (Card->LastCommand == 0) {
    // The first three rows are already on the panel. Show only the two
    // MSDC0 gates and clock selectors from the verified read-only pages.
    AsciiSPrint (
      Text, sizeof (Text), "LAST %08X TOP %04X GATES %u%u SET %u BACK %u",
      Card->LastConfig, MmioRead32 (A05_TOPCKGEN + 0x70) & 0x8783U,
      (MmioRead32 (A05_INFRACFG_AO + 0x94) >> 2) & 1U,
      (MmioRead32 (A05_INFRACFG_AO + 0xC8) >> 9) & 1U,
      (UINT32)Card->ClockTouched, (UINT32)Card->Restored
      );
  } else {
    AsciiSPrint (
      Text, sizeof (Text), "CMD%u EVT %08X R1 %08X SET %u BACK %u",
      Card->LastCommand, Card->LastEvents, Card->LastResponse,
      (UINT32)Card->ClockTouched, (UINT32)Card->Restored
      );
  }
  A05Show (3, Text);
}
