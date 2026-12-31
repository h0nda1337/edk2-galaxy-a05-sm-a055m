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
  // Optional lab hypothesis. Supply either an integer SourceHz, or a
  // 22-bit PCW with one post-divider code and SourceHz set to zero.
  UINT32  Pcw;
  UINT32  PostCode;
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
// the fast clock. For a PLL hypothesis, compare exact fractions, then
// report nominal Hz rounded up. No clock configuration or measurement.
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

// HS200 is a separate command/data calibration. Only the QEMU application
// supplies a CMD21 callback. No host register or card access lives here.
#define A05_CMD21_BYTES     128U
#define A05_HS200_TAPS      64U
#define A05_HS200_EDGES     2U
#define A05_HS200_PASSES    3U
#define A05_HS200_RECHECKS  8U

typedef struct {
  UINT32  Command;
  UINT32  Control;
  UINT32  Edge;     // Logical edge, not an IOCON/PATCH register value.
} A05_HS200_PAD;

typedef struct {
  UINT32  R1;
  UINT32  Bytes;
  UINT8   Pattern[A05_CMD21_BYTES];
} A05_CMD21_REPLY;

typedef struct {
  UINT64         Common[A05_HS200_EDGES];
  A05_HS200_PAD  Selected;
  UINT32         First;
  UINT32         Count;
  UINT32         Center;
  UINT32         CardHz;
  UINT32         Divisor;
} A05_HS200_RESULT;

// EFI_CRC_ERROR represents a recovered miss with an idle controller.
// An unhandled transport error, false R1 or silent data error aborts.
typedef
EFI_STATUS
(EFIAPI *A05_CMD21_PROBE) (
  IN OUT VOID                 *Context,
  IN CONST A05_HS200_PAD      *Pad,
  IN UINT32                   Opcode,
  IN UINT32                   Argument,
  OUT A05_CMD21_REPLY         *Reply
  );

VOID
A05TuningPattern (
  OUT UINT8  *Block
  );

// The caller supplies a previously verified HS200 reference and a logical
// sampling edge. Only the CMD/DAT delay bits can change in the TOP words.
EFI_STATUS
A05QualifyHs200 (
  IN CONST A05_HS400_LINK  *Link,
  IN CONST EMMC_EXT_CSD    *Reference,
  IN CONST A05_HS200_PAD   *Initial,
  IN A05_CMD21_PROBE       Probe,
  IN OUT VOID              *Context,
  OUT A05_HS200_RESULT     *Result
  );

#endif
