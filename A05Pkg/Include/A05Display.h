#ifndef A05_DISPLAY_H
#define A05_DISPLAY_H

#include <Base.h>

typedef struct {
  UINT32  Width;
  UINT32  Height;
  UINT32  Stride;
  UINT32  Size;
} A05_DISPLAY_MODE;

BOOLEAN
EFIAPI
A05CheckMode (
  IN CONST VOID          *Fdt,
  OUT A05_DISPLAY_MODE   *Mode
  );

#endif
