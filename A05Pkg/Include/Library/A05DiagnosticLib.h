#ifndef A05_DIAGNOSTIC_LIB_H
#define A05_DIAGNOSTIC_LIB_H

#include <Library/A05EarlyMemoryLib.h>

typedef enum {
  A05StageSec,
  A05StageMmu,
  A05StageDxe,
  A05StageApplication,
  A05StageCount
} A05_DIAGNOSTIC_STAGE;

/**
  Paint a non-overlapping strip in the first MiB of a validated LK allocation.
  Before the stack switch Display must be the output of A05ReadFramebuffer.
  After the MMU switch only a display published in a checked HOB may be used.
**/
VOID
EFIAPI
A05PaintStage (
  IN CONST A05_MEMORY_RANGE  *Display,
  IN A05_DIAGNOSTIC_STAGE   Stage
  );

VOID
EFIAPI
A05PaintStageFromHob (
  IN A05_DIAGNOSTIC_STAGE  Stage
  );

#endif
