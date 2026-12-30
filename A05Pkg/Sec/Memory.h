#ifndef A05_SEC_MEMORY_H
#define A05_SEC_MEMORY_H

#include <PiPei.h>
#include <Library/A05EarlyMemoryLib.h>

#define A05_QEMU_PL011     BIT0
#define A05_QEMU_FW_CFG    BIT1
#define A05_QEMU_RAM_BOOT  BIT2
#define A05_MSDC0_PAGE     BIT3

EFI_STATUS
EFIAPI
A05ConfigureMmu (
  IN CONST VOID              *Fdt,
  IN UINT64                  ImageBase,
  IN UINT32                  ImageSize,
  IN UINT64                  FvBase,
  IN UINT32                  FvSize,
  IN BOOLEAN                 UseQemuMmio,
  IN BOOLEAN                 UsePhoneUart,
  IN UINTN                   Devices,
  IN CONST A05_MEMORY_RANGE  *Display
  );

#endif
