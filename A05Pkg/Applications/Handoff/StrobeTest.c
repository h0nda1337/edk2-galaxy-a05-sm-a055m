// Synthetic inputs only. This application never opens a disk or an MMC host.
#include "StrobeTest.h"
#include <Library/A05StrobeLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/PrintLib.h>

typedef struct {
  EMMC_EXT_CSD  Reply;
  UINT32        Calls;
  UINT32        Failure;
} MODEL;

STATIC
EFI_STATUS
EFIAPI
Simulate (
  IN OUT VOID       *Context,
  IN UINT32         TopDs,
  OUT EMMC_EXT_CSD  *Response
  )
{
  STATIC CONST UINT32  Masks[3] = { 0x001FFF80U, 0x003FFF00U, 0x000FFE00U };
  MODEL                *Model;
  UINT32               Tap;
  UINT32               Pass;

  Model = Context;
  Pass  = Model->Calls++ / 32;
  Tap   = (TopDs & A05_DS_MASK) >> 10;
  if ((TopDs & ~A05_DS_MASK) != 0x10014U) {
    return EFI_DEVICE_ERROR;
  }
  if ((Pass < 3) && ((Masks[Pass] & (1U << Tap)) == 0)) {
    return EFI_CRC_ERROR;
  }
  if ((Pass == 3) && (Model->Failure == 1) && (Tap == 16)) {
    return EFI_CRC_ERROR;
  }
  if ((Model->Failure == 2) && (Model->Calls == 8)) {
    return EFI_TIMEOUT;
  }
  CopyMem (Response, &Model->Reply, sizeof (*Response));
  if ((Model->Failure == 3) && (Model->Calls == 104)) {
    Response->SecCount[2] ^= 1;
  }
  return EFI_SUCCESS;
}

EFI_STATUS
A05StrobeTest (
  IN EFI_SYSTEM_TABLE  *Table
  )
{
  STATIC CONST A05_HS400_LINK  Link = { 400000000U, 1800000U, 700000U, 8, 0x12814U };
  STATIC CONST EFI_STATUS      Errors[] = { EFI_SUCCESS, EFI_CRC_ERROR, EFI_TIMEOUT, EFI_COMPROMISED_DATA };
  STATIC CONST UINT32          Calls[] = { 104, 99, 8, 104 };
  MODEL                        Model;
  EMMC_EXT_CSD                 Ref;
  A05_STROBE                   Result;
  EFI_STATUS                   Status;
  CHAR16                       Line[96];
  UINT32                       I;

  ZeroMem (&Ref, sizeof (Ref));
  Ref.ExtCsdRev   = 8;
  Ref.HsTiming    = 2;
  Ref.DeviceType  = 0x57;
  Ref.SecCount[1] = 0xC0;
  Ref.SecCount[2] = 0x47;
  Ref.SecCount[3] = 7;
  CopyMem (&Model.Reply, &Ref, sizeof (Ref));
  Model.Reply.HsTiming = 3;

  for (I = 0; I < ARRAY_SIZE (Errors); I++) {
    Model.Failure = I;
    Model.Calls   = 0;
    Status = A05QualifyStrobe (&Link, &Ref, Simulate, &Model, &Result);
    if ((Status != Errors[I]) || (Model.Calls != Calls[I])) {
      return EFI_DEVICE_ERROR;
    }
    if (I != 0) {
      if (!IsZeroBuffer (&Result, sizeof (Result))) {
        return EFI_DEVICE_ERROR;
      }
      continue;
    }
    UnicodeSPrint (Line, sizeof (Line), L"A05 SIM HS400 %u DIV %u MAP %08X TAP %u WIDTH %u DS %08X\r\n",
                   Result.CardHz, Result.Divisor, Result.Common, Result.Center, Result.Count, Result.FinalDs);
    Status = Table->ConOut->OutputString (Table->ConOut, Line);
    if (EFI_ERROR (Status)) {
      return Status;
    }
  }

  return Table->ConOut->OutputString (Table->ConOut, L"A05 SIM REJECT CRC TIMEOUT DATA\r\n");
}
