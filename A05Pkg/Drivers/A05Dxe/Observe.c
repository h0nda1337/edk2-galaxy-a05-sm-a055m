// A05P14. Read the same three status registers as the clock failure panel.
// No clock programming, card switches or access to partition payloads here.
#include "Msdc.h"
#include <Library/BaseMemoryLib.h>
#include <Library/IoLib.h>
#include <Library/PrintLib.h>

#if defined (A05_MSDC_OVERLAP) || !defined (A05_MSDC_SYSTEM)
#error The observation profile requires the qualified system window and the original DMA path.
#endif

BOOLEAN
A05ObserveClock (
  IN OUT A05_CARD  *Card,
  IN BOOLEAN       First
  )
{
  UINT32  Top;
  UINT32  Gates;

  Top    = MmioRead32 (A05_TOPCKGEN + 0x70) & 0x8783U;
  Gates  = (MmioRead32 (A05_INFRACFG_AO + 0x94) >> 2) & 1U;
  Gates |= ((MmioRead32 (A05_INFRACFG_AO + 0xC8) >> 9) & 1U) << 1;
  if (First) {
    Card->Selector = Top;
    Card->Gates    = Gates;
  } else if ((Top != Card->Selector) || (Gates != Card->Gates)) {
    Card->Failure = "CLOCK PATH CHANGED";
    return FALSE;
  }
  return TRUE;
}

BOOLEAN
A05RepeatHeader (
  IN OUT A05_CARD  *Card,
  IN OUT UINT8     *Buffer
  )
{
  UINT8   *Scratch;
  UINTN   Pass;
  UINTN   I;

  // Reuse the first sector of the unused entry-array buffer. The original
  // header stays intact until the GPT checks. Never choose a majority.
  Scratch = Buffer + SECTOR_BYTES;
  for (Pass = 2; Pass <= 3; Pass++) {
    for (I = 0; I < SECTOR_BYTES; I++) {
      Scratch[I] = (UINT8)~Buffer[I];
    }
    if (!A05ReadSectors (Card, 1, 1, Scratch)) {
      return FALSE;
    }
    if (CompareMem (Buffer, Scratch, SECTOR_BYTES) != 0) {
      Card->Failure = (Pass == 2) ? "GPT UNSTABLE 2" : "GPT UNSTABLE 3";
      return FALSE;
    }
  }

  if (IsZeroBuffer (Buffer, SECTOR_BYTES)) {
    Card->Failure = "GPT ALL ZERO";
    return FALSE;
  }
  for (I = 0; I < SECTOR_BYTES; I++) {
    if (Buffer[I] != MAX_UINT8) {
      return TRUE;
    }
  }
  Card->Failure = "GPT ALL FF";
  return FALSE;
}

VOID
A05ShowLink (
  IN CONST A05_CARD  *Card,
  IN CONST CHAR8     *Phase
  )
{
  CHAR8  Text[64];

  // At most 58 cells including a ten-digit sector count. R is 7 or 8.
  // H and L are the raw HS_TIMING and GENERIC_CMD6_TIME bytes, not rates.
  AsciiSPrint (
    Text, sizeof (Text), "A05P14 %u H%02X T%02X R%u L%02X C%08X P%04X G%u V%u %a",
    Card->SectorCount, Card->TimingByte, Card->DeviceType, Card->Revision, Card->SwitchTime,
    Card->FirstConfig, Card->Selector, Card->Gates, Card->LayoutVariant, Phase
    );
  A05Show (0, Text);
}
