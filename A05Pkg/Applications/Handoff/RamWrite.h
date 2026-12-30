// Only linked into the QEMU Shell. No device path or external protocol.
#ifndef A05_RAM_WRITE_H
#define A05_RAM_WRITE_H

#include <Uefi.h>

EFI_STATUS
A05CheckRamWrites (
  IN EFI_SYSTEM_TABLE  *Table,
  IN BOOLEAN           InjectError,
  IN BOOLEAN           Timed
  );

#endif
