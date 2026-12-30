#ifndef A05_LAB_LINUX_H_
#define A05_LAB_LINUX_H_

#include <Library/A05EarlyMemoryLib.h>

BOOLEAN
A05ValidateRamBoot (
  IN CONST VOID               *Fdt,
  IN CONST A05_MEMORY_LAYOUT  *Layout
  );

BOOLEAN
A05ValidateVirtualDtb (
  IN UINT64                   Fd,
  IN CONST VOID               *Fdt,
  IN CONST A05_MEMORY_LAYOUT  *Layout
  );

BOOLEAN
A05PublishVirtualDtb (
  VOID
  );

#endif
