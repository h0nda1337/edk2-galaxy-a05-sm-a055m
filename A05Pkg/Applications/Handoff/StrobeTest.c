// Synthetic inputs only. This application never opens a disk or an MMC host.
#include "StrobeTest.h"
#include <Library/A05StrobeLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/PrintLib.h>

STATIC CONST A05_HS400_LINK  mLink = { 400000000U, 1800000U, 700000U, 8, 0x12814U };

STATIC
VOID
MakeReference (
  OUT EMMC_EXT_CSD  *Ref
  )
{
  ZeroMem (Ref, sizeof (*Ref));
  Ref->ExtCsdRev   = 8;
  Ref->HsTiming    = 2;
  Ref->DeviceType  = 0x57;
  Ref->SecCount[1] = 0xC0;
  Ref->SecCount[2] = 0x47;
  Ref->SecCount[3] = 7;
}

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
  STATIC CONST EFI_STATUS      Errors[] = { EFI_SUCCESS, EFI_CRC_ERROR, EFI_TIMEOUT, EFI_COMPROMISED_DATA };
  STATIC CONST UINT32          Calls[] = { 104, 99, 8, 104 };
  MODEL                        Model;
  EMMC_EXT_CSD                 Ref;
  A05_STROBE                   Result;
  EFI_STATUS                   Status;
  CHAR16                       Line[96];
  UINT32                       I;

  MakeReference (&Ref);
  CopyMem (&Model.Reply, &Ref, sizeof (Ref));
  Model.Reply.HsTiming = 3;

  for (I = 0; I < ARRAY_SIZE (Errors); I++) {
    Model.Failure = I;
    Model.Calls   = 0;
    Status = A05QualifyStrobe (&mLink, &Ref, Simulate, &Model, &Result);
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

STATIC
EFI_STATUS
EFIAPI
SimulateCmd21 (
  IN OUT VOID                 *Context,
  IN CONST A05_HS200_PAD      *Pad,
  IN UINT32                   Opcode,
  IN UINT32                   Argument,
  OUT A05_CMD21_REPLY         *Reply
  )
{
  MODEL   *Model;
  UINT32  Tap;
  UINT32  Start;
  UINT32  Last;

  Model = Context;
  Model->Calls++;
  if ((Opcode != 21) || (Argument != 0) || (Pad->Edge > 1) ||
      ((Pad->Command & ~0xFFFU) != 0xACF05000U) ||
      (Pad->Control != (0x80000003U | ((Pad->Command & 0xFFFU) << 2)))) {
    return EFI_DEVICE_ERROR;
  }
  Tap = ((Pad->Command & BIT10) != 0) ? 32 + (Pad->Command & 31) : (Pad->Command >> 5) & 31;
  Start = (Pad->Edge == 0) ? 8 : 38;
  Last  = (Pad->Edge == 0) ? 13 : 50;
  if (Model->Failure == 1) {
    Start = 28;
    Last  = 35;
  }
  if ((Model->Failure == 2) && (Model->Calls == 64)) {
    return EFI_TIMEOUT;
  }
  if ((Tap < Start) || (Tap > Last) || ((Model->Failure == 3) && (Model->Calls == 387))) {
    return EFI_CRC_ERROR;
  }
  Reply->R1    = 0x900;
  Reply->Bytes = A05_CMD21_BYTES;
  A05TuningPattern (Reply->Pattern);
  if (Model->Calls == 392) {
    if (Model->Failure == 4) {
      Reply->Bytes--;
    } else if (Model->Failure == 5) {
      Reply->R1 ^= BIT8;
    } else if (Model->Failure == 6) {
      Reply->Pattern[127] ^= 1;
    }
  }
  return EFI_SUCCESS;
}

EFI_STATUS
A05Hs200Test (
  IN EFI_SYSTEM_TABLE  *Table
  )
{
  STATIC CONST A05_HS200_PAD  Pad = { 0xACF05001U, 0x80000003U, 0 };
  STATIC CONST EFI_STATUS     Errors[] = {
    EFI_SUCCESS, EFI_CRC_ERROR, EFI_TIMEOUT, EFI_CRC_ERROR,
    EFI_DEVICE_ERROR, EFI_DEVICE_ERROR, EFI_COMPROMISED_DATA
  };
  STATIC CONST UINT32         Calls[] = { 392, 384, 64, 387, 392, 392, 392 };
  MODEL                       Model;
  EMMC_EXT_CSD                Ref;
  A05_HS200_RESULT            Result;
  EFI_STATUS                  Status;
  CHAR16                      Line[96];
  UINT32                      I;

  MakeReference (&Ref);
  for (I = 0; I < ARRAY_SIZE (Errors); I++) {
    Model.Failure = I;
    Model.Calls   = 0;
    SetMem (&Result, sizeof (Result), 0xA5);
    Status = A05QualifyHs200 (&mLink, &Ref, &Pad, SimulateCmd21, &Model, &Result);
    if ((Status != Errors[I]) || (Model.Calls != Calls[I])) {
      return EFI_DEVICE_ERROR;
    }
    if (I != 0) {
      if (!IsZeroBuffer (&Result, sizeof (Result))) {
        return EFI_DEVICE_ERROR;
      }
      continue;
    }
    UnicodeSPrint (Line, sizeof (Line), L"A05 SIM HS200 CMD21 EDGE %u TAP %u WIDTH %u CMD %08X DAT %08X\r\n",
                   Result.Selected.Edge, Result.Center, Result.Count, Result.Selected.Command, Result.Selected.Control);
    Status = Table->ConOut->OutputString (Table->ConOut, Line);
    if (EFI_ERROR (Status)) {
      return Status;
    }
  }
  return Table->ConOut->OutputString (Table->ConOut, L"A05 SIM REJECT BANK TIMEOUT CRC SHORT R1 DATA\r\n");
}
