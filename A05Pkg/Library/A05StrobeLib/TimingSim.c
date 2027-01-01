// Convert the P15 laboratory's logical link steps to register images.
// Only linked in a diskless lab. This unit contains no register accesses.
#include <Library/A05TimingSim.h>
#include <Library/BaseMemoryLib.h>
#include "Pll.h"

#define P15_CFG         0x02200199U
#define RATE_FIELDS     0x007FFF00U
#define CLOCK_OUT       BIT1
#define STABLE          BIT7
#define READY_TRAN      0x900U
#define CLOCK_LIMIT_US  20000U
#define MAX_POLLS       100000U

STATIC_ASSERT (sizeof (A05_SIM_REGS) == 7 * sizeof (UINT32), "Register image has no padding");

typedef struct {
  A05_TIMING_MODEL  Model;
  VOID              *Context;
  A05_SIM_REGS      Entry;
  A05_TIMING_FRAME  Current;
  UINT32            Low;
  UINT32            High;
  UINT32            NextMode;
  UINT32            HostSteps;
} TIMING;

STATIC
EFI_STATUS
Check (
  IN OUT TIMING  *T,
  OUT VOID       *Data OPTIONAL,
  IN UINT32      Size
  )
{
  A05_TIMING_FRAME  *F;
  A05_TIMING_ACK    Ack;
  UINTN             I;
  EFI_STATUS        Status;

  F = &T->Current;
  // No address is used for the transfer. The model must supply a fresh
  // readback, even when a training point falls outside the data eye.
  ZeroMem (&Ack, sizeof (Ack));
  // An omitted byte must be detectable even when the expected byte is 0.
  for (I = 0; I < sizeof (Ack.Seen); I++) {
    ((UINT8 *)&Ack.Seen)[I] = (UINT8)~((CONST UINT8 *)&F->Target)[I];
  }
  Ack.Bytes = ~Size;
  Ack.R1 = MAX_UINT32;
  Ack.ElapsedUs = MAX_UINT32;
  Ack.Miss = MAX_UINT32;
  Status = T->Model (T->Context, F, &Ack, Data, Size);
  if (Status != EFI_SUCCESS) {
    // An unclassified transport CRC must never be scored as a bad tap.
    return (Status == EFI_TIMEOUT) ? Status : EFI_DEVICE_ERROR;
  }
  if ((Ack.Polls > MAX_POLLS) || (Ack.ElapsedUs > F->TimeoutUs)) {
    return EFI_TIMEOUT;
  }
  if ((Ack.Polls == 0) || (Ack.Idle != 1) ||
      (CompareMem (&Ack.Seen, &F->Target, sizeof (Ack.Seen)) != 0) ||
      (Ack.R1 != ((F->Command == 0) ? 0 : READY_TRAN))) {
    return EFI_DEVICE_ERROR;
  }
  if (Ack.Miss != 0) {
    if ((Ack.Miss == 1) && (Ack.Bytes == 0) &&
        ((F->Step == A05_FRAME_TUNE) || (F->Step == A05_FRAME_STROBE))) {
      return EFI_CRC_ERROR;
    }
    return EFI_DEVICE_ERROR;
  }
  return (Ack.Bytes == Size) ? EFI_SUCCESS : EFI_DEVICE_ERROR;
}

STATIC
VOID
Begin (
  IN OUT TIMING  *T,
  IN UINT32      Step
  )
{
  T->Current.Step      = Step;
  T->Current.Command   = 0;
  T->Current.Arg       = 0;
  T->Current.Blocks    = 0;
  T->Current.GatedCfg  = 0;
  T->Current.TimeoutUs = CLOCK_LIMIT_US;
}

STATIC
EFI_STATUS
Clock (
  IN OUT TIMING  *T,
  IN UINT32      Mode,
  IN UINT32      Hz
  )
{
  // Divisors, not rounded MHz labels, select the simulated clock fields.
  // DDR52 and low HS400 use /8. Low SDR uses 4*2. Both high modes use /2.
  STATIC CONST UINT8  Path[] = {
    A05SimSdr, A05SimHs200, A05SimHs200, A05SimSdr,
    A05SimDdr, A05SimHs400, A05SimHs400, A05SimDdr
  };
  A05_TIMING_FRAME    *F;
  UINT32              Index;
  UINT32              Bits;
  BOOLEAN             Fast;

  F = &T->Current;
  Index = T->HostSteps;
  Fast = (Index == 2) || (Index == 5);
  if ((Index >= ARRAY_SIZE (Path)) || (Mode != Path[Index]) ||
      (Hz != (Fast ? T->High : T->Low)) ||
      (Mode != ((T->NextMode != 0) ? T->NextMode : F->Mode))) {
    return EFI_DEVICE_ERROR;
  }

  if (Mode == A05SimHs400) {
    Bits = (3U << 20) | (Fast ? BIT22 : BIT8);
  } else if (Mode == A05SimDdr) {
    Bits = (2U << 20) | BIT8;
  } else {
    Bits = Fast ? 0 : (2U << 8);
  }
  if ((Mode == A05SimDdr) && (F->Mode == A05SimHs400)) {
    // Restore all sampled fields on return, including unrelated bits.
    CopyMem (&F->Target, &T->Entry, sizeof (T->Entry));
  }
  F->Target.Cfg = (T->Entry.Cfg & ~RATE_FIELDS) | CLOCK_OUT | Bits;
  F->GatedCfg   = F->Target.Cfg & ~(CLOCK_OUT | STABLE);
  F->Mode       = Mode;
  F->Hz         = Hz;
  T->NextMode   = 0;
  T->HostSteps++;
  return Check (T, NULL, 0);
}

STATIC
EFI_STATUS
Switch (
  IN OUT TIMING                 *T,
  IN CONST A05_SIM_REQUEST      *Request
  )
{
  UINT32            Offset;
  UINT32            Value;
  A05_TIMING_FRAME  *F;

  F = &T->Current;
  Value = Request->Value;
  if (Request->TimeoutUs != 100000U) {
    return EFI_UNSUPPORTED;
  }
  if (F->Step == A05SimWidth) {
    if ((F->Hz != T->Low) ||
        !(((F->Mode == A05SimDdr) && (Value == 2)) || ((F->Mode == A05SimSdr) && (Value == 6)))) {
      return EFI_DEVICE_ERROR;
    }
    Offset = 183;
    T->NextMode = (Value == 2) ? A05SimSdr : A05SimDdr;
  } else {
    Offset = 185;
    if ((F->Mode == A05SimSdr) && (Value == 2)) {
      T->NextMode = A05SimHs200;
    } else if ((F->Mode == A05SimHs200) && (Value == 1)) {
      T->NextMode = A05SimSdr;
    } else if ((F->Mode == A05SimDdr) && (Value == 3)) {
      T->NextMode = A05SimHs400;
    } else if ((F->Mode == A05SimHs400) && (Value == 1) && (F->Hz == T->Low)) {
      T->NextMode = A05SimDdr;
    } else {
      return EFI_DEVICE_ERROR;
    }
  }
  // A simulated R1b SWITCH is confined to BUS_WIDTH and HS_TIMING.
  F->Command   = 6U | (7U << 7);
  F->Arg       = (3U << 24) | (Offset << 16) | (Value << 8) | 1U;
  F->TimeoutUs = Request->TimeoutUs;
  return Check (T, NULL, 0);
}

STATIC
EFI_STATUS
EFIAPI
Step (
  IN OUT VOID               *Context,
  IN CONST A05_SIM_REQUEST  *Request,
  OUT A05_SIM_REPLY         *Reply
  )
{
  TIMING            *T;
  A05_TIMING_FRAME  *F;
  EFI_STATUS        Status;
  UINT32            Bytes;

  T = Context;
  F = &T->Current;
  Begin (T, Request->Event);
  Bytes = 0;
  if ((T->NextMode != 0) && (F->Step != A05SimHost)) {
    return EFI_DEVICE_ERROR;
  }
  switch (F->Step) {
    case A05SimHost:
      Status = Clock (T, Request->Value, Request->Hertz);
      break;
    case A05SimWidth:
    case A05SimTiming:
      Status = Switch (T, Request);
      break;
    case A05SimStatus:
      F->Command = 13U | BIT7;
      F->Arg = 1U << 16; // Synthetic RCA only.
      Status = Check (T, NULL, 0);
      break;
    case A05SimExt:
      F->Command = 0x02000888U;
      F->Blocks = 1;
      Bytes = sizeof (EMMC_EXT_CSD);
      Status = Check (T, Reply->Data, Bytes);
      break;
    case A05SimPage:
      F->Command = 0x22001092U; // Eight blocks and AutoCMD23, as in PIO.
      F->Blocks = A05_SIM_PAGE / 512;
      F->Arg = 1490944U; // Fixed first page of the synthetic super fixture.
      Bytes = A05_SIM_PAGE;
      Status = Check (T, Reply->Data, Bytes);
      break;
    default:
      return EFI_UNSUPPORTED;
  }
  if (Status == EFI_SUCCESS) {
    Reply->Mode  = F->Mode;
    Reply->Hertz = F->Hz;
    Reply->Bytes = Bytes;
    Reply->Idle  = 1;
    Reply->R1    = READY_TRAN;
  }
  return Status;
}

STATIC
EFI_STATUS
EFIAPI
Tune (
  IN OUT VOID                *Context,
  IN CONST A05_HS200_PAD     *Pad,
  IN UINT32                  Opcode,
  IN UINT32                  Argument,
  OUT A05_CMD21_REPLY        *Reply
  )
{
  TIMING            *T;
  A05_TIMING_FRAME  *F;
  A05_SIM_REGS      *R;
  EFI_STATUS        Status;

  T = Context;
  F = &T->Current;
  R = &F->Target;
  if ((T->NextMode != 0) || (F->Mode != A05SimHs200) || (F->Hz != T->High) ||
      (Opcode != 21) || (Argument != 0) || (Pad->Edge > 1) ||
      (((Pad->Command ^ T->Entry.TopCmd) & ~0xFFFU) != 0) ||
      (((Pad->Control ^ T->Entry.TopControl) & ~0x3FFCU) != 0)) {
    return EFI_DEVICE_ERROR;
  }
  Begin (T, A05_FRAME_TUNE);
  R->TopCmd = Pad->Command;
  R->TopControl = Pad->Control;
  R->IoCon  = (R->IoCon & ~BIT1) | (Pad->Edge << 1);
  R->Patch0 = (R->Patch0 & ~BIT3) | (Pad->Edge << 3);
  R->Patch2 = (R->Patch2 & ~BIT25) | (Pad->Edge << 25);
  F->Command = Opcode | BIT7 | BIT11 | (A05_CMD21_BYTES << 16);
  F->Blocks = 1;
  Status = Check (T, Reply->Pattern, A05_CMD21_BYTES);
  if (Status == EFI_SUCCESS) {
    Reply->R1 = READY_TRAN;
    Reply->Bytes = A05_CMD21_BYTES;
  }
  return Status;
}

STATIC
EFI_STATUS
EFIAPI
Strobe (
  IN OUT VOID       *Context,
  IN UINT32         Word,
  OUT EMMC_EXT_CSD  *Response
  )
{
  TIMING            *T;
  A05_TIMING_FRAME  *F;

  T = Context;
  F = &T->Current;
  if ((T->NextMode != 0) || (F->Mode != A05SimHs400) || (F->Hz != T->High) ||
      (((Word ^ T->Entry.TopDs) & ~A05_DS_MASK) != 0)) {
    return EFI_DEVICE_ERROR;
  }
  Begin (T, A05_FRAME_STROBE);
  F->Target.TopDs = Word;
  F->Command = 0x02000888U;
  F->Blocks = 1;
  return Check (T, Response, sizeof (*Response));
}

EFI_STATUS
A05SimulateP15 (
  IN CONST A05_HS400_LINK  *Link,
  IN CONST EMMC_EXT_CSD    *Inherited,
  IN CONST A05_SIM_REGS    *Entry,
  IN CONST UINT8           *Page,
  IN A05_TIMING_MODEL      Model,
  IN OUT VOID              *Context,
  OUT A05_SIM_RESULT       *Result,
  OUT BOOLEAN              *Restored
  )
{
  TIMING          T;
  EMMC_EXT_CSD    Ref;
  A05_SIM_RESULT  Scan;
  A05_SIM_MODEL   Ops;
  A05_HS200_PAD   Pad;
  BOOLEAN         Back;
  EFI_STATUS      Status;
  EFI_STATUS      Closed;
  UINT32          Divisor;

  if ((Result == NULL) || (Restored == NULL)) {
    return EFI_INVALID_PARAMETER;
  }
  *Restored = FALSE;
  ZeroMem (Result, sizeof (*Result));
  if ((Link == NULL) || (Inherited == NULL) || (Entry == NULL) || (Page == NULL) ||
      (Model == NULL) || (Context == NULL)) {
    return EFI_INVALID_PARAMETER;
  }
  if ((Entry->Cfg != P15_CFG) || (Link->Pcw != 0xEC4ECU) || (Link->PostCode != 2) ||
      (Entry->TopDs != 0x12814U) || (Entry->TopDs != Link->TopDs) ||
      ((Entry->TopControl & BIT14) != 0) || (Inherited->ExtCsdRev != 8) ||
      (Inherited->DeviceType != 0x57) || (Inherited->GenericCmd6Time != 10) ||
      (Inherited->HsTiming != 1) || (Inherited->CmdSet != 0)) {
    return EFI_UNSUPPORTED;
  }
  ZeroMem (&T, sizeof (T));
  CopyMem (&Ref, Inherited, sizeof (Ref));
  Ref.HsTiming = 2;
  if (EFI_ERROR (A05PlanHs400 (Link, &Ref, &T.High, &Divisor)) || (Divisor != 2) ||
      !A05PllRate (Link, 8, 1, 52000000U, &T.Low)) {
    return EFI_UNSUPPORTED;
  }
  T.Model        = Model;
  T.Context      = Context;
  T.Current.Mode = A05SimDdr;
  T.Current.Hz   = T.Low;
  Pad.Command    = Entry->TopCmd;
  Pad.Control    = Entry->TopControl;
  Pad.Edge       = (Entry->IoCon >> 1) & 1U;
  Ops.Step       = Step;
  Ops.Cmd21      = Tune;
  Ops.Ext        = Strobe;
  Ops.Context    = &T;
  Ops.EntryDivisor = 8;
  CopyMem (&T.Entry, Entry, sizeof (*Entry));
  CopyMem (&T.Current.Target, Entry, sizeof (*Entry));
  Begin (&T, A05_FRAME_OPEN);
  T.Current.Target.Cfg |= CLOCK_OUT;
  T.Current.GatedCfg = Entry->Cfg & ~STABLE;
  Status = Check (&T, NULL, 0);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  Status = A05SimulateLink (Link, Inherited, A05SimDdr, &Pad, Page, &Ops, &Scan, &Back);
  if (!Back) {
    // Never guess an inverse switch after an unconfirmed transaction.
    return EFI_ERROR (Status) ? Status : EFI_DEVICE_ERROR;
  }
  T.Current.Target.Cfg &= ~CLOCK_OUT;
  if ((T.HostSteps != 8) || (T.NextMode != 0) ||
      (CompareMem (&T.Current.Target, &T.Entry, sizeof (T.Entry)) != 0)) {
    return EFI_DEVICE_ERROR;
  }
  Begin (&T, A05_FRAME_CLOSE);
  T.Current.GatedCfg = Entry->Cfg & ~STABLE;
  Closed = Check (&T, NULL, 0);
  if (EFI_ERROR (Closed)) {
    return Closed;
  }
  *Restored = TRUE;
  if (!EFI_ERROR (Status)) {
    CopyMem (Result, &Scan, sizeof (Scan));
  }
  return Status;
}
