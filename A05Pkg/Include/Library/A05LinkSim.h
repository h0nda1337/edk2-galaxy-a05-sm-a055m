// Scripted link exercise for A05Handoff.efi in the diskless QEMU Shell.
// These are semantic events, not MMIO values or command arguments.
#ifndef A05_LINK_SIM_H
#define A05_LINK_SIM_H

#include <Library/A05StrobeLib.h>

#define A05_SIM_PAGE  4096U

typedef enum {
  A05SimSdr = 1,
  A05SimDdr,
  A05SimHs200,
  A05SimHs400
} A05_SIM_MODE;

typedef enum {
  A05SimHost = 1,
  A05SimWidth,
  A05SimTiming,
  A05SimStatus,
  A05SimExt,
  A05SimPage
} A05_SIM_EVENT;

typedef struct {
  A05_SIM_EVENT  Event;
  UINT32         Value;       // Logical mode, BUS_WIDTH or HS_TIMING.
  UINT32         Hertz;       // Host events only.
  UINT32         TimeoutUs;   // Card changes only.
} A05_SIM_REQUEST;

typedef struct {
  UINT32   Idle;
  UINT32   Mode;              // Current host state on every exchange.
  UINT32   Hertz;
  UINT32   ElapsedUs;
  UINT32   R1;                // Model uses a strict, ready TRAN response.
  UINT32   Bytes;
  UINT8    Data[A05_SIM_PAGE];
} A05_SIM_REPLY;

typedef
EFI_STATUS
(EFIAPI *A05_SIM_STEP) (
  IN OUT VOID                *Context,
  IN CONST A05_SIM_REQUEST   *Request,
  OUT A05_SIM_REPLY          *Reply
  );

typedef struct {
  A05_SIM_STEP      Step;
  A05_CMD21_PROBE   Cmd21;
  A05_STROBE_PROBE  Ext;
  VOID              *Context;
  UINT32            EntryDivisor;  // DDR /8 or /12 with PCW, zero for fixed Hz.
} A05_SIM_MODEL;

typedef struct {
  UINT32            EntryHz;
  UINT32            LowHz;
  A05_HS200_RESULT  Hs200;
  A05_STROBE        Hs400;
} A05_SIM_RESULT;

// The fixed-Hz fixture starts at one quarter of the fast clock. The PLL
// fixture starts in DDR at its own rate and must return to that rate.
// A lost acknowledgement or uncertain host/card state ends the simulation
// immediately. Only the final comparison and status can confirm the return.
// ReferencePage is private test data. This interface has no LBA or write I/O.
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
  );

#endif
