// A05 1.8 V / 8-bit strobe qualification. No MMIO, commands or mode switches.
#ifndef A05_STROBE_LIB_H
#define A05_STROBE_LIB_H

#include <Uefi.h>
#include <IndustryStandard/Emmc.h>

#define A05_DS_TAPS      32U
#define A05_DS_PASSES    3U
#define A05_DS_RECHECKS  8U
#define A05_DS_MASK      0x00007C00U

typedef struct {
  UINT32  SourceHz;
  UINT32  SignalUv;
  UINT32  CoreUv;
  UINT32  Bits;
  UINT32  TopDs;
} A05_HS400_LINK;

typedef struct {
  UINT32  CardHz;
  UINT32  Divisor;
  UINT32  Pass[A05_DS_PASSES];
  UINT32  Common;
  UINT32  First;
  UINT32  Count;
  UINT32  Center;
  UINT32  FinalDs;
} A05_STROBE;

// A dry-run or future transport must provide one fresh, complete EXT_CSD
// under the requested strobe word. EFI_CRC_ERROR is a recoverable *data*
// miss only after confirming the host is quiescent. All other errors abort.
// The caller owns host/card transitions and restoration on every exit.
typedef
EFI_STATUS
(EFIAPI *A05_STROBE_PROBE) (
  IN OUT VOID          *Context,
  IN UINT32            TopDs,
  OUT EMMC_EXT_CSD     *Response
  );

// Check a known HS200 reference and measured board inputs before planning
// the fast clock. Neither this nor the scan configures the controller.
EFI_STATUS
A05PlanHs400 (
  IN CONST A05_HS400_LINK  *Link,
  IN CONST EMMC_EXT_CSD    *Reference,
  OUT UINT32               *CardHz,
  OUT UINT32               *Divisor
  );

// Consumes three directional sweeps plus independent margin checks. Only
// EFI_SUCCESS returns a usable result. The board must already be in HS400
// for a real probe. The QEMU laboratory supplies only simulated responses.
EFI_STATUS
A05QualifyStrobe (
  IN CONST A05_HS400_LINK  *Link,
  IN CONST EMMC_EXT_CSD    *Reference,
  IN A05_STROBE_PROBE      Probe,
  IN OUT VOID              *Context,
  OUT A05_STROBE           *Result
  );

#endif
