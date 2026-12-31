// Board-specific receive training policy. The laboratory exposes no MMC
// transport and does not map the TOP or clock registers.
#include <Library/A05StrobeLib.h>
#include <Library/BaseMemoryLib.h>
#include "Delay.h"
#include "Pll.h"

#define MIN_HZ          145807000U
#define MAX_HZ          200000000U
#define DS_SELECT       BIT16
#define DS_DLY3         20U
#define TAP_SHIFT       10U
#define MIN_SPAN        5U
#define TYPE_18V        (BIT1 | BIT2 | BIT4 | BIT6)
#define A05_SECTORS     122142720U

STATIC_ASSERT (sizeof (EMMC_EXT_CSD) == 512, "EXT_CSD");
STATIC_ASSERT (OFFSET_OF (EMMC_EXT_CSD, DeviceType) == 196, "Device type");
STATIC_ASSERT (OFFSET_OF (EMMC_EXT_CSD, BusWidth) == 183, "Write-only field");
STATIC_ASSERT (OFFSET_OF (EMMC_EXT_CSD, HsTiming) == 185, "Timing");

EFI_STATUS
A05PlanHs400 (
  IN CONST A05_HS400_LINK  *Link,
  IN CONST EMMC_EXT_CSD    *Reference,
  OUT UINT32               *CardHz,
  OUT UINT32               *Divisor
  )
{
  UINT32  Sectors;
  UINT32  Div;

  if ((CardHz == NULL) || (Divisor == NULL) || (CardHz == Divisor)) {
    return EFI_INVALID_PARAMETER;
  }
  *CardHz  = 0;
  *Divisor = 0;
  if ((Link == NULL) || (Reference == NULL)) {
    return EFI_INVALID_PARAMETER;
  }

  CopyMem (&Sectors, Reference->SecCount, sizeof (Sectors));
  if ((Sectors != A05_SECTORS) || (Reference->DataSectorSize != 0) ||
      (Reference->ExtCsdRev < 7) || (Reference->ExtCsdRev > 8) ||
      ((Reference->DeviceType & TYPE_18V) != TYPE_18V) ||
      ((Reference->PartitionConfig & 7) != 0) || (Reference->ModeConfig != 0) ||
      ((Reference->Reserved[15] & 1) != 0) || ((Reference->HsTiming & 15) != 2)) {
    return EFI_UNSUPPORTED;
  }
  if ((Link->Bits != 8) || (Link->SignalUv != 1800000U) ||
      (Link->CoreUv < 700000U) || (Link->CoreUv > 800000U) ||
      ((Link->TopDs & (DS_SELECT | 31U)) != (DS_SELECT | DS_DLY3))) {
    return EFI_UNSUPPORTED;
  }

  // A nominal source rounded to whole Hz can be odd. Derive the card
  // rate directly from the PLL hypothesis, retaining the old strict
  // divisibility checks for the original, integer-only input.
  if ((Link->Pcw != 0) || (Link->PostCode != 0)) {
    for (Div = 2; Div <= 4; Div += 2) {
      if (A05PllRate (Link, Div, MIN_HZ, MAX_HZ, CardHz)) {
        *Divisor = Div;
        return EFI_SUCCESS;
      }
    }
    return EFI_UNSUPPORTED;
  }

  // Consider only the two undivided HS400 paths (CKDIV = 0). Compare
  // before division, so an odd Hz above the rated maximum cannot round in.
  Div = (Link->SourceHz <= 2U * MAX_HZ) ? 2U : 4U;
  if ((Link->SourceHz < Div * MIN_HZ) || (Link->SourceHz > Div * MAX_HZ) ||
      ((Link->SourceHz % Div) != 0)) {
    return EFI_UNSUPPORTED;
  }

  *Divisor = Div;
  *CardHz  = Link->SourceHz / Div;
  return EFI_SUCCESS;
}

STATIC
UINT32
Distance (
  IN UINT32  A,
  IN UINT32  B
  )
{
  return (A < B) ? B - A : A - B;
}

// Delay cells are linear. Do not combine taps 31 and 0. Prefer the widest
// common run, then a center nearest the initial setting, then the lower tap.
BOOLEAN
A05SelectWindow (
  IN UINT32   Common,
  IN UINT32   Hint,
  OUT UINT32  *First,
  OUT UINT32  *Count,
  OUT UINT32  *Center
  )
{
  UINT32  Tap;
  UINT32  Start;
  UINT32  Length;
  UINT32  Mid;

  *First  = 0;
  *Count  = 0;
  *Center = 0;
  Tap     = 0;
  while (Tap < A05_DS_TAPS) {
    if ((Common & (1U << Tap)) == 0) {
      Tap++;
      continue;
    }
    Start = Tap;
    do {
      Tap++;
    } while ((Tap < A05_DS_TAPS) && ((Common & (1U << Tap)) != 0));
    Length = Tap - Start;
    Mid    = Start + (Length - 1) / 2;
    if (((Length & 1) == 0) && (Mid < Hint)) {
      Mid++;
    }

    if ((Length > *Count) ||
        ((Length == *Count) &&
         (Distance (Mid, Hint) < Distance (*Center, Hint)))) {
      *First  = Start;
      *Count  = Length;
      *Center = Mid;
    }
  }
  return *Count >= MIN_SPAN;
}

STATIC
EFI_STATUS
Observe (
  IN A05_STROBE_PROBE    Probe,
  IN OUT VOID            *Context,
  IN UINT32              TopDs,
  IN CONST EMMC_EXT_CSD  *Expected
  )
{
  union {
    EMMC_EXT_CSD  Csd;
    UINT32        Words[128];
  } Response;
  EFI_STATUS  Status;
  UINTN       I;

  // Poison every byte before every call. A short "successful" transfer
  // must not reuse a preceding good response.
  for (I = 0; I < sizeof (Response); I++) {
    ((UINT8 *)&Response)[I] = (UINT8)~((CONST UINT8 *)Expected)[I];
  }
  Status = Probe (Context, TopDs, &Response.Csd);
  if (Status != EFI_SUCCESS) {
    return EFI_ERROR (Status) ? Status : EFI_DEVICE_ERROR;
  }

  // BUS_WIDTH is write-only. The link width is an independent host input.
  // Deliberately reject any other unexpected change, even after a good CRC.
  Response.Csd.BusWidth = Expected->BusWidth;
  if (CompareMem (&Response.Csd, Expected, sizeof (*Expected)) != 0) {
    return EFI_COMPROMISED_DATA;
  }

  return EFI_SUCCESS;
}

EFI_STATUS
A05QualifyStrobe (
  IN CONST A05_HS400_LINK  *Link,
  IN CONST EMMC_EXT_CSD    *Reference,
  IN A05_STROBE_PROBE      Probe,
  IN OUT VOID              *Context,
  OUT A05_STROBE           *Result
  )
{
  STATIC CONST INT8  Check[A05_DS_RECHECKS] = { 0, -2, 2, -1, 1, 0, 0, 0 };
  A05_STROBE         Scan;
  EMMC_EXT_CSD       Expected;
  UINT32             Pass;
  UINT32             Index;
  UINT32             Tap;
  UINT32             Fixed;
  UINT32             Initial;
  EFI_STATUS         Status;

  if (Result == NULL) {
    return EFI_INVALID_PARAMETER;
  }
  ZeroMem (Result, sizeof (*Result));
  if (Probe == NULL) {
    return EFI_INVALID_PARAMETER;
  }
  ZeroMem (&Scan, sizeof (Scan));
  Status = A05PlanHs400 (Link, Reference, &Scan.CardHz, &Scan.Divisor);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  CopyMem (&Expected, Reference, sizeof (Expected));
  Expected.HsTiming = (Expected.HsTiming & 0xF0) | 3U;
  Fixed            = Link->TopDs & ~A05_DS_MASK;
  Initial          = (Link->TopDs & A05_DS_MASK) >> TAP_SHIFT;
  Scan.Common      = MAX_UINT32;
  for (Pass = 0; Pass < A05_DS_PASSES; Pass++) {
    for (Index = 0; Index < A05_DS_TAPS; Index++) {
      // Forward, backward, then a coprime stride to expose order effects.
      Tap = (Pass == 0) ? Index : ((Pass == 1) ? 31U - Index : ((Index * 13U + 7U) & 31U));
      Status = Observe (Probe, Context, Fixed | (Tap << TAP_SHIFT), &Expected);
      if (Status == EFI_SUCCESS) {
        Scan.Pass[Pass] |= 1U << Tap;
      } else if (Status != EFI_CRC_ERROR) {
        return Status;
      }
    }
    Scan.Common &= Scan.Pass[Pass];
    if (Scan.Common == 0) {
      return EFI_CRC_ERROR;
    }
  }

  if (!A05SelectWindow (Scan.Common, Initial, &Scan.First, &Scan.Count, &Scan.Center)) {
    return EFI_CRC_ERROR;
  }
  for (Index = 0; Index < A05_DS_RECHECKS; Index++) {
    Tap = (UINT32)((INT32)Scan.Center + Check[Index]);
    Status = Observe (Probe, Context, Fixed | (Tap << TAP_SHIFT), &Expected);
    if (Status != EFI_SUCCESS) {
      return Status;
    }
  }

  Scan.FinalDs = Fixed | (Scan.Center << TAP_SHIFT);
  CopyMem (Result, &Scan, sizeof (Scan));
  return EFI_SUCCESS;
}
