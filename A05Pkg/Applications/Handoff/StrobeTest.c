// Synthetic inputs only. This application never opens a disk or an MMC host.
#include "StrobeTest.h"
#include <Library/A05LinkSim.h>
#include <Library/A05StrobeLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/PrintLib.h>

STATIC CONST A05_HS400_LINK  mLink = { 400000000U, 1800000U, 700000U, 8, 0x12814U, 0, 0 };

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
    if (EFI_ERROR (Status)) {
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
    if (EFI_ERROR (Status)) {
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

// The laboratory owns only a RAM page and the two synthetic tuning models.
typedef struct {
  EMMC_EXT_CSD        Card;
  MODEL               Command;
  MODEL               Strobe;
  CONST UINT8         *Page;
  UINT32              Width;
  UINT32              Mode;
  UINT32              Hertz;
  UINT32              FastHz;
  UINT32              Steps;
  UINT32              Fault;
  BOOLEAN             Pending;
} LINK_MODEL;

STATIC
EFI_STATUS
EFIAPI
SimulatedStep (
  IN OUT VOID               *Context,
  IN CONST A05_SIM_REQUEST  *Request,
  OUT A05_SIM_REPLY         *Reply
  )
{
  LINK_MODEL  *Link;
  UINT32      Mode;

  Link = Context;
  Link->Steps++;
  Reply->Idle  = 1;
  Reply->R1    = 0x900;
  Reply->Mode  = Link->Mode;
  Reply->Hertz = Link->Hertz;
  if (((Link->Fault == 6) && (Link->Steps == 1)) || ((Link->Fault == 7) && (Link->Steps == 31)) ||
      ((Link->Fault == 9) && (Link->Steps == 32))) {
    Reply->Hertz++;
  }
  if (Link->Pending && (Request->Event != A05SimHost)) {
    return EFI_DEVICE_ERROR;
  }
  switch (Request->Event) {
    case A05SimWidth:
    case A05SimTiming:
      if (Request->TimeoutUs != 30000) {
        return EFI_DEVICE_ERROR;
      }
      if (Request->Event == A05SimWidth) {
        Link->Width = Request->Value;
      } else {
        Link->Card.HsTiming = (UINT8)Request->Value;
      }
      Link->Pending = TRUE;
      Reply->ElapsedUs = (Link->Fault == 1) ? 30001 : 30000;
      break;
    case A05SimHost:
      Mode = (Link->Card.HsTiming == 1) ? ((Link->Width == 2) ? A05SimSdr : A05SimDdr) :
             ((Link->Card.HsTiming == 2) ? A05SimHs200 : A05SimHs400);
      if ((Request->Value != Mode) ||
          ((Mode >= A05SimHs200) && ((Mode == A05SimHs200) != (Link->Width == 2)))) {
        return EFI_DEVICE_ERROR;
      }
      Link->Mode    = Mode;
      Link->Hertz   = Request->Hertz;
      Link->Pending = FALSE;
      Reply->Mode   = Mode;
      Reply->Hertz  = Link->Hertz;
      if ((Link->Fault == 3) && (Mode == A05SimHs400) && (Link->Hertz == 50000000)) {
        Reply->Hertz++;
      }
      break;
    case A05SimStatus:
      break;
    case A05SimExt:
      Reply->Bytes = sizeof (Link->Card);
      CopyMem (Reply->Data, &Link->Card, Reply->Bytes);
      break;
    case A05SimPage:
      Reply->Bytes = A05_SIM_PAGE;
      CopyMem (Reply->Data, Link->Page, Reply->Bytes);
      if ((Link->Fault == 2) && (Link->Mode == A05SimHs400)) {
        Reply->Data[A05_SIM_PAGE - 1] ^= 1;
      }
      break;
    default:
      return EFI_UNSUPPORTED;
  }
  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
EFIAPI
LinkCmd21 (
  IN OUT VOID                 *Context,
  IN CONST A05_HS200_PAD      *Pad,
  IN UINT32                   Opcode,
  IN UINT32                   Argument,
  OUT A05_CMD21_REPLY         *Reply
  )
{
  LINK_MODEL  *Link;

  Link = Context;
  if ((Link->Mode != A05SimHs200) || (Link->Hertz != Link->FastHz) || Link->Pending) {
    return EFI_DEVICE_ERROR;
  }
  return SimulateCmd21 (&Link->Command, Pad, Opcode, Argument, Reply);
}

STATIC
EFI_STATUS
EFIAPI
LinkDs (
  IN OUT VOID       *Context,
  IN UINT32         TopDs,
  OUT EMMC_EXT_CSD  *Response
  )
{
  LINK_MODEL  *Link;

  Link = Context;
  if ((Link->Mode != A05SimHs400) || (Link->Hertz != Link->FastHz) ||
      (Link->Command.Calls != 392) || Link->Pending) {
    return EFI_DEVICE_ERROR;
  }
  CopyMem (&Link->Strobe.Reply, &Link->Card, sizeof (Link->Card));
  return Simulate (&Link->Strobe, TopDs, Response);
}

EFI_STATUS
A05LinkTest (
  IN EFI_SYSTEM_TABLE  *Table
  )
{
  STATIC CONST A05_HS200_PAD  Pad = { 0xACF05001U, 0x80000003U, 0 };
  STATIC CONST A05_HS400_LINK  Pll = { 0, 1800000U, 700000U, 8, 0x12814U, 0x1713B1U, 2 };
  STATIC CONST EFI_STATUS     Expected[] = {
    EFI_SUCCESS, EFI_TIMEOUT, EFI_COMPROMISED_DATA, EFI_DEVICE_ERROR, EFI_DEVICE_ERROR, EFI_CRC_ERROR,
    EFI_DEVICE_ERROR, EFI_DEVICE_ERROR, EFI_SUCCESS, EFI_DEVICE_ERROR
  };
  STATIC CONST UINT32         Steps[] = { 31, 4, 31, 25, 10, 20, 1, 31, 35, 32 };
  LINK_MODEL                  Link;
  UINT32                      EntryHz;
  A05_SIM_MODEL               Model;
  A05_SIM_RESULT              Result;
  UINT8                       Page[A05_SIM_PAGE];
  EMMC_EXT_CSD                Ref;
  UINT32                      I;
  BOOLEAN                     Restored;
  EFI_STATUS                  Status;

  MakeReference (&Ref);
  Ref.GenericCmd6Time = 3;
  Ref.HsTiming        = 1;
  Model.Step          = SimulatedStep;
  Model.Cmd21         = LinkCmd21;
  Model.Ext           = LinkDs;
  Model.Context       = &Link;
  for (I = 0; I < sizeof (Page); I++) {
    Page[I] = (UINT8)(I * 31U + (I >> 8));
  }

  for (I = 0; I < ARRAY_SIZE (Expected); I++) {
    ZeroMem (&Link, sizeof (Link));
    CopyMem (&Link.Card, &Ref, sizeof (Ref));
    Link.Page            = Page;
    Link.Mode            = A05SimDdr;
    Link.Width           = 6;
    // Synthetic fractional clock, with a DDR entry rate different
    // from the low rate used to change modes. Fault 9 loses its return.
    Model.EntryDivisor   = (I >= 8) ? 12 : 0;
    EntryHz              = (I >= 8) ? 49999993U : 50000000U;
    Link.FastHz          = (I >= 8) ? 149999978U : 200000000U;
    Link.Hertz           = EntryHz;
    Link.Fault           = I;
    Link.Command.Failure = (I == 4) ? 4 : 0;
    Link.Strobe.Failure  = (I == 5) ? 1 : 0;
    SetMem (&Result, sizeof (Result), 0xA5);
    Status = A05SimulateLink ((I >= 8) ? &Pll : &mLink, &Ref, A05SimDdr, &Pad, Page, &Model, &Result, &Restored);
    if ((Status != Expected[I]) || (Link.Steps != Steps[I]) ||
        (Restored != ((I == 0) || (I == 2) || (I == 8))) ||
        (Restored && ((Link.Mode != A05SimDdr) || (Link.Width != 6) ||
                      (Link.Hertz != EntryHz) || Link.Pending || (Link.Card.HsTiming != 1)))) {
      return EFI_DEVICE_ERROR;
    }
    if (EFI_ERROR (Status)) {
      if (!IsZeroBuffer (&Result, sizeof (Result))) {
        return EFI_DEVICE_ERROR;
      }
      continue;
    }
    if ((Result.Hs200.Center != 44) || (Result.Hs400.Center != 14) ||
        (Result.Hs400.CardHz != Link.FastHz) || (Result.Hs200.CardHz != Link.FastHz) ||
        (Result.LowHz != ((I == 8) ? 37499995U : 50000000U)) || (Result.EntryHz != EntryHz) ||
        (Link.Command.Calls != 392) || (Link.Strobe.Calls != 104)) {
      return EFI_DEVICE_ERROR;
    }
  }

  return Table->ConOut->OutputString (
                          Table->ConOut,
                          L"A05 SIM DDR HS200 HS400 DDR STEPS 31 PAGE 4096 BACK 1\r\n"
                          L"A05 SIM PLL DDR 49999993 LOW 37499995 FAST 149999978 STEPS 35 BACK 1\r\n"
                          L"A05 SIM REJECT SWITCH DATA CLOCK CMD21 STROBE\r\n"
                          );
}
