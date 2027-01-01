// The QEMU Shell supplies the register echoes and all card bytes from RAM.
#include "StrobeTest.h"
#include <Library/A05TimingSim.h>
#include <Library/BaseMemoryLib.h>

typedef struct {
  EMMC_EXT_CSD  Card;
  CONST UINT8   *Page;
  UINT32        Steps;
  UINT32        Fault;
} FIXTURE;

STATIC
EFI_STATUS
EFIAPI
Respond (
  IN OUT VOID                  *Context,
  IN CONST A05_TIMING_FRAME    *Frame,
  OUT A05_TIMING_ACK           *Ack,
  OUT VOID                     *Data OPTIONAL,
  IN UINT32                    Capacity
  )
{
  FIXTURE             *M;
  CONST A05_SIM_REGS  *R;
  UINT32              Delay;

  M = Context;
  M->Steps++;
  R = &Frame->Target;
  if ((M->Steps > 529) || ((Frame->Command & BIT13) != 0)) {
    return EFI_DEVICE_ERROR;
  }
  CopyMem (&Ack->Seen, R, sizeof (*R));
  Ack->Idle      = 1;
  Ack->Polls     = 1;
  Ack->ElapsedUs = 1;
  Ack->R1        = (Frame->Command == 0) ? 0 : 0x900U;
  Ack->Bytes     = Capacity;
  Ack->Miss      = 0;
  switch (Frame->Step) {
    case A05SimTiming:
      M->Card.HsTiming = (UINT8)(Frame->Arg >> 8);
      break;
    case A05_FRAME_TUNE:
      if ((Capacity != A05_CMD21_BYTES) || (R->Cfg != 0x0200009BU) ||
          ((R->IoCon & BIT1) != ((R->Patch0 & BIT3) >> 2)) ||
          ((R->IoCon & BIT1) != ((R->Patch2 & BIT25) >> 24))) {
        return EFI_DEVICE_ERROR;
      }
      Delay = R->TopCmd & 31U;
      // Only the second bank on the falling edge returns a full pattern.
      if (((R->IoCon & BIT1) == 0) || ((R->TopCmd & BIT10) == 0) || (Delay < 6) || (Delay > 18)) {
        Ack->Miss = 1;
        Ack->Bytes = 0;
      } else {
        A05TuningPattern (Data);
      }
      break;
    case A05_FRAME_STROBE:
      if (R->Cfg != 0x0270009BU) {
        return EFI_DEVICE_ERROR;
      }
      Delay = (R->TopDs & A05_DS_MASK) >> 10;
      if ((Delay < 10) || (Delay > 18)) {
        Ack->Miss = 1;
        Ack->Bytes = 0;
        break;
      }
      // Fall through to the ordinary EXT_CSD response.
    case A05SimExt:
      if (Capacity != sizeof (M->Card)) {
        return EFI_DEVICE_ERROR;
      }
      CopyMem (Data, &M->Card, Capacity);
      break;
    case A05SimPage:
      if ((Capacity != A05_SIM_PAGE) || (Frame->Arg != 1490944U) || (Frame->Blocks != 8)) {
        return EFI_DEVICE_ERROR;
      }
      CopyMem (Data, M->Page, Capacity);
      if ((M->Fault == 4) && (Frame->Mode == A05SimHs400)) {
        ((UINT8 *)Data)[A05_SIM_PAGE - 1] ^= 1;
      }
      break;
    case A05_FRAME_OPEN:
    case A05_FRAME_CLOSE:
    case A05SimWidth:
    case A05SimStatus:
    case A05SimHost:
      break;
    default:
      return EFI_UNSUPPORTED;
  }
  if ((M->Fault == 1) && (M->Steps == 5)) {
    Ack->ElapsedUs = 100001;
  } else if ((M->Fault == 2) && (M->Steps == 12)) {
    Ack->Seen.Patch2 ^= BIT25;
  } else if ((M->Fault == 3) && (M->Steps == 414)) {
    Ack->Seen.TopDs ^= BIT10;
  } else if ((M->Fault == 5) && (Frame->Step == A05_FRAME_CLOSE)) {
    Ack->Seen.Cfg ^= BIT1;
  }
  return EFI_SUCCESS;
}

EFI_STATUS
A05TimingTest (
  IN EFI_SYSTEM_TABLE  *Table
  )
{
  STATIC CONST A05_HS400_LINK  Link = { 0, 1800000, 700000, 8, 0x12814, 0xEC4EC, 2 };
  STATIC CONST A05_SIM_REGS    Entry = { 0x02200199, 0, 8, 0, 0xACF05001, 0x80000003, 0x12814 };
  STATIC CONST EFI_STATUS      Expected[] = {
    EFI_SUCCESS, EFI_TIMEOUT, EFI_DEVICE_ERROR, EFI_DEVICE_ERROR,
    EFI_COMPROMISED_DATA, EFI_DEVICE_ERROR
  };
  STATIC CONST UINT32          Steps[] = { 529, 5, 12, 414, 529, 529 };
  UINT8                        Page[A05_SIM_PAGE];
  EMMC_EXT_CSD                 Card;
  A05_SIM_RESULT               Result;
  FIXTURE                      M;
  BOOLEAN                      Restored;
  EFI_STATUS                   Status;
  UINT32                       I;
  UINT32                       Sectors;

  ZeroMem (&Card, sizeof (Card));
  Sectors = 122142720U;
  CopyMem (Card.SecCount, &Sectors, sizeof (Sectors));
  Card.HsTiming = 1;
  Card.ExtCsdRev = 8;
  Card.GenericCmd6Time = 10;
  Card.DeviceType = 0x57;
  for (I = 0; I < sizeof (Page); I++) {
    Page[I] = (UINT8)(I + (I >> 7));
  }
  for (I = 0; I < ARRAY_SIZE (Expected); I++) {
    CopyMem (&M.Card, &Card, sizeof (Card));
    M.Page = Page;
    M.Steps = 0;
    M.Fault = I;
    SetMem (&Result, sizeof (Result), 0xA5);
    Status = A05SimulateP15 (&Link, &Card, &Entry, Page, Respond, &M, &Result, &Restored);
    if ((Status != Expected[I]) || (M.Steps != Steps[I]) ||
        (Restored != ((I == 0) || (I == 4))) ||
        (Restored && (CompareMem (&M.Card, &Card, sizeof (Card)) != 0))) {
      return EFI_DEVICE_ERROR;
    }
    if (I == 0) {
      if ((Result.EntryHz != 47999985U) || (Result.Hs200.CardHz != 191999939U) ||
          (Result.Hs400.CardHz != 191999939U) || (Result.Hs200.Selected.Edge != 1) ||
          (Result.Hs200.Center != 44) || (Result.Hs400.Center != 14)) {
        return EFI_DEVICE_ERROR;
      }
    } else if (!IsZeroBuffer (&Result, sizeof (Result))) {
      return EFI_DEVICE_ERROR;
    }
  }
  return Table->ConOut->OutputString (
                          Table->ConOut,
                          L"A05 SIM REGS 529 DDR 47999985 FAST 191999939 BACK 1\r\n"
                          L"A05 SIM REJECT TIME EDGE DS PAGE GATE\r\n"
                          );
}
