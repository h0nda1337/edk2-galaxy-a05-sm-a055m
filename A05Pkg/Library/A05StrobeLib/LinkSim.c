// QEMU-only timing choreography. No transport, platform addresses or I/O.
// The mock owns the electrical state and supplies all replies synchronously.
#include <Library/A05LinkSim.h>
#include <Library/BaseMemoryLib.h>
#include "Pll.h"

#define READY_TRAN  0x900U
#define WIDTH_SDR8  2U
#define WIDTH_DDR8  6U
#define TIMING_HS   1U
#define TIMING_200  2U
#define TIMING_400  3U

STATIC_ASSERT (OFFSET_OF (EMMC_EXT_CSD, GenericCmd6Time) == 248, "CMD6 timeout");

typedef struct {
  CONST A05_SIM_MODEL  *Model;
  CONST UINT8          *Page;
  UINT32               TimeoutUs;
  UINT32               LowHz;
  UINT32               FastHz;
  UINT32               Mode;
  UINT32               Hertz;
  BOOLEAN              Changed;
} SESSION;

// A short "success", an unconfirmed mode or a stale response is fatal.
// The write-only BUS_WIDTH byte is the sole exception in the EXT_CSD.
STATIC
EFI_STATUS
Exchange (
  IN OUT SESSION          *Session,
  IN A05_SIM_EVENT        Event,
  IN UINT32               Value,
  IN UINT32               Hertz,
  IN CONST EMMC_EXT_CSD   *Expected OPTIONAL,
  OUT BOOLEAN             *PageMismatch OPTIONAL
  )
{
  A05_SIM_REQUEST  Request;
  A05_SIM_REPLY    Reply;
  EFI_STATUS       Status;
  UINT32           Size;
  UINT32           I;
  CONST UINT8      *Data;

  Request.Event     = Event;
  Request.Value     = Value;
  Request.Hertz     = Hertz;
  Request.TimeoutUs = ((Event == A05SimWidth) || (Event == A05SimTiming)) ? Session->TimeoutUs : 0;
  Size = (Event == A05SimExt) ? sizeof (*Expected) : ((Event == A05SimPage) ? A05_SIM_PAGE : 0);
  Data = (Event == A05SimExt) ? (CONST UINT8 *)Expected : Session->Page;
  ZeroMem (&Reply, OFFSET_OF (A05_SIM_REPLY, Data));
  for (I = 0; I < Size; I++) {
    Reply.Data[I] = (UINT8)~Data[I];
  }
  Status = Session->Model->Step (Session->Model->Context, &Request, &Reply);
  if (Status != EFI_SUCCESS) {
    return EFI_ERROR (Status) ? Status : EFI_DEVICE_ERROR;
  }

  if ((Request.TimeoutUs != 0) && (Reply.ElapsedUs > Request.TimeoutUs)) {
    return EFI_TIMEOUT;
  }
  if ((Reply.Idle != 1) || (Reply.Bytes != Size)) {
    return EFI_DEVICE_ERROR;
  }
  if (Event == A05SimHost) {
    if ((Reply.Mode != Value) || (Reply.Hertz != Hertz)) {
      return EFI_DEVICE_ERROR;
    }
    Session->Mode  = Value;
    Session->Hertz = Hertz;
    return EFI_SUCCESS;
  }
  if ((Reply.R1 != READY_TRAN) || (Reply.Mode != Session->Mode) || (Reply.Hertz != Session->Hertz)) {
    return EFI_DEVICE_ERROR;
  }
  if (Event == A05SimExt) {
    Reply.Data[OFFSET_OF (EMMC_EXT_CSD, BusWidth)] = Expected->BusWidth;
  }
  if ((Size != 0) && (CompareMem (Reply.Data, Data, Size) != 0)) {
    if (PageMismatch == NULL) {
      return EFI_COMPROMISED_DATA;
    }

    // The middle test page alone may fail with an acknowledged idle link.
    // Retain the error, check status and exercise the normal return path.
    *PageMismatch = TRUE;
  }
  return EFI_SUCCESS;
}

// After an uncertain switch, stop. Never infer a safe inverse operation
// from the previous state or send a second switch without an idle response.
STATIC
EFI_STATUS
Change (
  IN OUT SESSION    *Session,
  IN A05_SIM_EVENT  Field,
  IN UINT32         Setting,
  IN A05_SIM_MODE   Mode,
  IN BOOLEAN        Fast
  )
{
  EFI_STATUS  Status;

  Status = Exchange (Session, Field, Setting, 0, NULL, NULL);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  Status = Exchange (Session, A05SimHost, Mode, Fast ? Session->FastHz : Session->LowHz, NULL, NULL);
  if (EFI_ERROR (Status) || (Mode == A05SimHs400)) {
    // HS400 status follows the simulated strobe qualification.
    return Status;
  }
  return Exchange (Session, A05SimStatus, 0, 0, NULL, NULL);
}

STATIC
EFI_STATUS
Train (
  IN OUT SESSION           *Session,
  IN CONST A05_HS400_LINK  *Link,
  IN CONST EMMC_EXT_CSD    *Hs200,
  IN CONST A05_HS200_PAD   *Pad,
  OUT A05_SIM_RESULT       *Scan
  )
{
  CONST A05_SIM_MODEL  *Model;
  EFI_STATUS           Status;
  EMMC_EXT_CSD         Expected;

  Model = Session->Model;
  Status = Change (Session, A05SimTiming, TIMING_200, A05SimHs200, FALSE);
  if (!EFI_ERROR (Status)) {
    Status = Exchange (Session, A05SimHost, A05SimHs200, Session->FastHz, NULL, NULL);
  }
  if (!EFI_ERROR (Status)) {
    Status = A05QualifyHs200 (Link, Hs200, Pad, Model->Cmd21, Model->Context, &Scan->Hs200);
  }
  if (!EFI_ERROR (Status)) {
    Status = Exchange (Session, A05SimExt, 0, 0, Hs200, NULL);
  }
  if (!EFI_ERROR (Status)) {
    Status = Exchange (Session, A05SimStatus, 0, 0, NULL, NULL);
  }
  if (!EFI_ERROR (Status)) {
    Status = Change (Session, A05SimTiming, TIMING_HS, A05SimSdr, FALSE);
  }
  if (!EFI_ERROR (Status)) {
    Status = Change (Session, A05SimWidth, WIDTH_DDR8, A05SimDdr, FALSE);
  }
  if (!EFI_ERROR (Status)) {
    Status = Change (Session, A05SimTiming, TIMING_400, A05SimHs400, TRUE);
  }
  if (!EFI_ERROR (Status)) {
    Status = A05QualifyStrobe (Link, Hs200, Model->Ext, Model->Context, &Scan->Hs400);
  }
  if (!EFI_ERROR (Status)) {
    Status = Exchange (Session, A05SimStatus, 0, 0, NULL, NULL);
  }
  if (!EFI_ERROR (Status)) {
    CopyMem (&Expected, Hs200, sizeof (Expected));
    Expected.HsTiming = TIMING_400;
    Status = Exchange (Session, A05SimExt, 0, 0, &Expected, NULL);
  }
  return Status;
}

EFI_STATUS
A05SimulateLink (
  IN CONST A05_HS400_LINK  *Link,
  IN CONST EMMC_EXT_CSD    *Inherited,
  IN A05_SIM_MODE          Start,
  IN CONST A05_HS200_PAD   *Pad,
  IN CONST UINT8           *ReferencePage,
  IN CONST A05_SIM_MODEL   *Model,
  OUT A05_SIM_RESULT       *Result,
  OUT BOOLEAN              *Restored
  )
{
  SESSION         Session;
  EMMC_EXT_CSD    Hs200;
  A05_SIM_RESULT  Scan;
  EFI_STATUS      Status;
  UINT32          Divisor;

  if ((Result == NULL) || (Restored == NULL)) {
    return EFI_INVALID_PARAMETER;
  }
  ZeroMem (Result, sizeof (*Result));
  *Restored = FALSE;
  if ((Link == NULL) || (Inherited == NULL) || (Pad == NULL) || (ReferencePage == NULL) ||
      (Model == NULL) || (Model->Step == NULL) || (Model->Cmd21 == NULL) || (Model->Ext == NULL)) {
    return EFI_INVALID_PARAMETER;
  }

  // Only the default drive strength, known voltage/width and known HS
  // starting conditions are modeled. No attempt is made to change power.
  if (((Start != A05SimSdr) && (Start != A05SimDdr)) ||
      (Inherited->HsTiming != TIMING_HS) || (Inherited->GenericCmd6Time == 0) ||
      (Inherited->CmdSet != 0) || (Pad->Edge >= A05_HS200_EDGES) || ((Pad->Control & BIT14) != 0)) {
    return EFI_UNSUPPORTED;
  }
  CopyMem (&Hs200, Inherited, sizeof (Hs200));
  Hs200.HsTiming = TIMING_200;
  Status = A05PlanHs400 (Link, &Hs200, &Session.FastHz, &Divisor);
  if (EFI_ERROR (Status)) {
    return EFI_UNSUPPORTED;
  }
  ZeroMem (&Scan, sizeof (Scan));
  if (Link->Pcw == 0) {
    if ((Model->EntryDivisor != 0) || ((Session.FastHz % 4) != 0)) {
      return EFI_UNSUPPORTED;
    }
    Session.LowHz = Session.FastHz / 4;
    Scan.EntryHz  = Session.LowHz;
  } else {
    // ceil(ceil(rate) / 4) is ceil(rate / 4). Do not increase the
    // inherited DDR rate before changing the simulated bus width.
    Session.LowHz = (Session.FastHz + 3U) / 4;
    if ((Start != A05SimDdr) || ((Model->EntryDivisor != 8) && (Model->EntryDivisor != 12)) ||
        !A05PllRate (Link, Model->EntryDivisor, 1, 52000000U, &Scan.EntryHz) ||
        (Scan.EntryHz < Session.LowHz)) {
      return EFI_UNSUPPORTED;
    }
  }
  Session.Model     = Model;
  Session.Page      = ReferencePage;
  Session.TimeoutUs = 10000U * Inherited->GenericCmd6Time;
  Session.Mode      = Start;
  Session.Hertz     = Scan.EntryHz;
  Session.Changed   = FALSE;
  Scan.LowHz        = Session.LowHz;

  Status = Exchange (&Session, A05SimStatus, 0, 0, NULL, NULL);
  if (!EFI_ERROR (Status)) {
    Status = Exchange (&Session, A05SimExt, 0, 0, Inherited, NULL);
  }
  if (!EFI_ERROR (Status)) {
    Status = Exchange (&Session, A05SimPage, 0, 0, NULL, NULL);
  }
  if (!EFI_ERROR (Status) && (Scan.EntryHz != Session.LowHz)) {
    Status = Exchange (&Session, A05SimHost, Start, Session.LowHz, NULL, NULL);
    if (!EFI_ERROR (Status)) {
      Status = Exchange (&Session, A05SimStatus, 0, 0, NULL, NULL);
    }
  }
  if (!EFI_ERROR (Status) && (Start == A05SimDdr)) {
    Status = Change (&Session, A05SimWidth, WIDTH_SDR8, A05SimSdr, FALSE);
  }
  if (!EFI_ERROR (Status)) {
    Status = Train (&Session, Link, &Hs200, Pad, &Scan);
  }
  if (!EFI_ERROR (Status)) {
    Status = Exchange (&Session, A05SimPage, 0, 0, NULL, &Session.Changed);
  }
  if (!EFI_ERROR (Status)) {
    Status = Exchange (&Session, A05SimStatus, 0, 0, NULL, NULL);
  }

  // Only a confirmed HS400 state is eligible for this modeled return.
  if (!EFI_ERROR (Status)) {
    Status = Exchange (&Session, A05SimHost, A05SimHs400, Session.LowHz, NULL, NULL);
  }
  if (!EFI_ERROR (Status)) {
    Status = Change (&Session, A05SimTiming, TIMING_HS, A05SimDdr, FALSE);
  }
  if (!EFI_ERROR (Status) && (Start == A05SimSdr)) {
    Status = Change (&Session, A05SimWidth, WIDTH_SDR8, A05SimSdr, FALSE);
  }
  if (!EFI_ERROR (Status) && (Scan.EntryHz != Session.LowHz)) {
    Status = Exchange (&Session, A05SimHost, Start, Scan.EntryHz, NULL, NULL);
    if (!EFI_ERROR (Status)) {
      Status = Exchange (&Session, A05SimStatus, 0, 0, NULL, NULL);
    }
  }
  if (!EFI_ERROR (Status)) {
    Status = Exchange (&Session, A05SimExt, 0, 0, Inherited, NULL);
  }
  if (!EFI_ERROR (Status)) {
    Status = Exchange (&Session, A05SimPage, 0, 0, NULL, NULL);
  }
  if (!EFI_ERROR (Status)) {
    Status = Exchange (&Session, A05SimStatus, 0, 0, NULL, NULL);
  }
  if (EFI_ERROR (Status)) {
    return Status;
  }
  if ((Session.Mode != (UINT32)Start) || (Session.Hertz != Scan.EntryHz)) {
    return EFI_DEVICE_ERROR;
  }
  *Restored = TRUE;
  if (Session.Changed) {
    return EFI_COMPROMISED_DATA;
  }
  CopyMem (Result, &Scan, sizeof (Scan));
  return EFI_SUCCESS;
}
