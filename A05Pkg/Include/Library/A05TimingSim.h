// Register images for the P15 laboratory. No MMIO or physical transport.
#ifndef A05_TIMING_SIM_H
#define A05_TIMING_SIM_H

#include <Library/A05LinkSim.h>

typedef struct {
  UINT32  Cfg;
  UINT32  IoCon;
  UINT32  Patch0;
  UINT32  Patch2;
  UINT32  TopCmd;
  UINT32  TopControl;
  UINT32  TopDs;
} A05_SIM_REGS;

// Steps 1..6 have the same numbers as A05_SIM_EVENT.
#define A05_FRAME_TUNE     7U
#define A05_FRAME_STROBE   8U
#define A05_FRAME_OPEN     9U
#define A05_FRAME_CLOSE   10U

typedef struct {
  UINT32        Step;
  UINT32        Mode;
  UINT32        Hz;
  UINT32        Command;
  UINT32        Arg;
  UINT32        Blocks;
  UINT32        TimeoutUs;
  UINT32        GatedCfg;  // Intermediate target during a clock step only.
  A05_SIM_REGS  Target;
} A05_TIMING_FRAME;

typedef struct {
  A05_SIM_REGS  Seen;
  UINT32        Idle;
  UINT32        Polls;
  UINT32        ElapsedUs;
  UINT32        R1;
  UINT32        Bytes;
  UINT32        Miss;      // 1 only after a recovered, idle training data CRC.
} A05_TIMING_ACK;

// A fixture must fill the complete observation and any synthetic payload.
// Data is the caller's poisoned destination. This is a numerical model,
// without a register base, memory mapping, clock API or hardware callbacks.
typedef
EFI_STATUS
(EFIAPI *A05_TIMING_MODEL) (
  IN OUT VOID                    *Context,
  IN CONST A05_TIMING_FRAME      *Frame,
  OUT A05_TIMING_ACK             *Ack,
  OUT VOID                       *Data OPTIONAL,
  IN UINT32                      Capacity
  );

// Only the observed P15 PLL word and DDR52 configuration are modeled.
// Restored requires both the verified logical return and the gated readback.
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
  );

#endif
