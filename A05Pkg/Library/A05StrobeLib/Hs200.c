// Laboratory CMD21 qualification for the 8-bit A05 path. The callback
// models a single completed transaction. This file performs no I/O.
#include <Library/A05StrobeLib.h>
#include <Library/BaseMemoryLib.h>
#include "Delay.h"

STATIC_ASSERT (A05_HS200_TAPS == 2 * A05_DS_TAPS, "Two delay banks");
STATIC_ASSERT (A05_CMD21_BYTES == 128, "8-bit CMD21");

VOID
A05TuningPattern (
  OUT UINT8  *Block
  )
{
  UINT32  I;
  UINT8   Pair;

  // Build the fixed eMMC 8-line tuning block. The second sequence starts
  // one byte later than the first relative to the 64-byte boundary.
  SetMem (Block, A05_CMD21_BYTES, 0xFF);
  Block[2] = Block[6] = Block[7] = 0;
  SetMem (&Block[10], 12, 0xCC);
  Block[13] = Block[17] = Block[18] = 0x33;
  for (I = 0; I < 4; I++) {
    Pair = (UINT8)(0xFFU ^ (0x11U << I));
    Block[25 + 9 * I] = Pair;
    Block[29 + 9 * I] = Pair;
    Block[30 + 9 * I] = Pair;
    Block[62 - I]     = Pair;
  }
  CopyMem (Block + 65, Block, 63);
}

STATIC
VOID
SetPad (
  IN CONST A05_HS200_PAD  *Initial,
  IN UINT32               Edge,
  IN UINT32               Tap,
  OUT A05_HS200_PAD       *Pad
  )
{
  UINT32  Primary;
  UINT32  Secondary;

  // A055MUBUGDZB2 joint CMD/DAT path. Do not infer continuity between
  // a saturated first stage and an enabled second stage at delay zero.
  Primary   = MIN (Tap, 31U);
  Secondary = (Tap < 32) ? 0 : Tap - 32;
  Pad->Command = (Initial->Command & ~0xFFFU) | BIT11 | (Primary << 5) |
                 ((Tap < 32) ? 0 : BIT10) | Secondary;
  Pad->Control = (Initial->Control & ~0x3FFCU) | BIT13 | (Primary << 7) |
                 ((Tap < 32) ? 0 : BIT12) | (Secondary << 2);
  Pad->Edge    = Edge;
}

STATIC
EFI_STATUS
Sample (
  IN A05_CMD21_PROBE      Probe,
  IN OUT VOID             *Context,
  IN CONST A05_HS200_PAD  *Pad,
  IN CONST UINT8          *Expected
  )
{
  A05_CMD21_REPLY  Reply;
  EFI_STATUS       Status;
  UINT32           I;

  Reply.R1    = 0;
  Reply.Bytes = 0;
  for (I = 0; I < A05_CMD21_BYTES; I++) {
    Reply.Pattern[I] = (UINT8)~Expected[I];
  }
  Status = Probe (Context, Pad, EMMC_SEND_TUNING_BLOCK, 0, &Reply);
  if (Status != EFI_SUCCESS) {
    return EFI_ERROR (Status) ? Status : EFI_DEVICE_ERROR;
  }
  if ((Reply.R1 != 0x900U) || (Reply.Bytes != sizeof (Reply.Pattern))) {
    return EFI_DEVICE_ERROR;
  }
  return (CompareMem (Reply.Pattern, Expected, sizeof (Reply.Pattern)) == 0) ?
         EFI_SUCCESS : EFI_COMPROMISED_DATA;
}

STATIC
BOOLEAN
SelectBank (
  IN CONST A05_HS200_PAD  *Initial,
  IN OUT A05_HS200_RESULT *Scan
  )
{
  UINT32  I;
  UINT32  Edge;
  UINT32  Offset;
  UINT32  Mask;
  UINT32  First;
  UINT32  Count;
  UINT32  Center;

  // Traverse the initial edge first and then the other. For ties keep
  // the earlier bank. Each bank is scored around its lower midpoint.
  for (I = 0; I < A05_HS200_EDGES; I++) {
    Edge = Initial->Edge ^ I;
    for (Offset = 0; Offset < A05_HS200_TAPS; Offset += A05_DS_TAPS) {
      Mask = (UINT32)(Scan->Common[Edge] >> Offset);
      if (A05SelectWindow (Mask, 15, &First, &Count, &Center) && (Count > Scan->Count)) {
        Scan->Count  = Count;
        Scan->First  = Offset + First;
        Scan->Center = Offset + Center;
        SetPad (Initial, Edge, Scan->Center, &Scan->Selected);
      }
    }
  }
  return Scan->Count != 0;
}

EFI_STATUS
A05QualifyHs200 (
  IN CONST A05_HS400_LINK  *Link,
  IN CONST EMMC_EXT_CSD    *Reference,
  IN CONST A05_HS200_PAD   *Initial,
  IN A05_CMD21_PROBE       Probe,
  IN OUT VOID              *Context,
  OUT A05_HS200_RESULT     *Result
  )
{
  STATIC CONST INT8  Check[A05_HS200_RECHECKS] = { 0, -2, 2, -1, 1, 0, 0, 0 };
  A05_HS200_RESULT   Scan;
  A05_HS200_PAD      Pad;
  UINT8              Expected[A05_CMD21_BYTES];
  UINT32             Pass;
  UINT32             Index;
  UINT32             Edge;
  UINT32             Tap;
  UINT64             Valid;
  EFI_STATUS         Status;

  if (Result == NULL) {
    return EFI_INVALID_PARAMETER;
  }
  ZeroMem (Result, sizeof (*Result));
  if ((Initial == NULL) || (Probe == NULL)) {
    return EFI_INVALID_PARAMETER;
  }
  if ((Initial->Edge >= A05_HS200_EDGES) || ((Initial->Control & BIT14) != 0)) {
    return EFI_UNSUPPORTED;
  }

  ZeroMem (&Scan, sizeof (Scan));
  Status = A05PlanHs400 (Link, Reference, &Scan.CardHz, &Scan.Divisor);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  A05TuningPattern (Expected);
  for (Edge = 0; Edge < A05_HS200_EDGES; Edge++) {
    Scan.Common[Edge] = MAX_UINT64;
    for (Pass = 0; Pass < A05_HS200_PASSES; Pass++) {
      Valid = 0;
      for (Index = 0; Index < A05_HS200_TAPS; Index++) {
        Tap = (Pass == 0) ? Index : ((Pass == 1) ? 63U - Index : ((Index * 13U + 7U) & 63U));
        SetPad (Initial, Edge, Tap, &Pad);
        Status = Sample (Probe, Context, &Pad, Expected);
        if (Status == EFI_SUCCESS) {
          Valid |= 1ULL << Tap;
        } else if (Status != EFI_CRC_ERROR) {
          return Status;
        }
      }
      Scan.Common[Edge] &= Valid;
    }
  }

  if (!SelectBank (Initial, &Scan)) {
    return EFI_CRC_ERROR;
  }
  for (Index = 0; Index < A05_HS200_RECHECKS; Index++) {
    Tap = (UINT32)((INT32)Scan.Center + Check[Index]);
    SetPad (Initial, Scan.Selected.Edge, Tap, &Pad);
    Status = Sample (Probe, Context, &Pad, Expected);
    if (Status != EFI_SUCCESS) {
      return Status;
    }
  }
  CopyMem (Result, &Scan, sizeof (Scan));
  return EFI_SUCCESS;
}
