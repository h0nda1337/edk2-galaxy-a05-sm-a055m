// Select one linear 32-tap window. Ties favor proximity to the hint.
#ifndef A05_DELAY_H
#define A05_DELAY_H

#include <Uefi.h>

BOOLEAN
A05SelectWindow (
  IN UINT32   Common,
  IN UINT32   Hint,
  OUT UINT32  *First,
  OUT UINT32  *Count,
  OUT UINT32  *Center
  );

#endif
