#ifndef A05_SEC_SERVICES_H
#define A05_SEC_SERVICES_H

#include <Library/A05PlatformMmioLib.h>

BOOLEAN
EFIAPI
A05CheckStorage (
  IN CONST VOID               *Fdt,
  IN CONST A05_PLATFORM_MMIO  *Mmio,
  IN CONST A05_MEMORY_LAYOUT  *Layout
  );

BOOLEAN
EFIAPI
A05CheckServices (
  IN CONST VOID               *Fdt,
  IN CONST A05_PLATFORM_MMIO  *Mmio
  );

#endif
