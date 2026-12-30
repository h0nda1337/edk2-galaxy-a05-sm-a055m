// Firmware-volume applications exposed by the A05 boot manager.
#ifndef A05_BDS_H_
#define A05_BDS_H_

#include <PiDxe.h>
#include <A05MemoryReport.h>

EFI_STATUS
A05LoadFirmwareApp (
  IN  CONST EFI_GUID  *File,
  OUT EFI_HANDLE      *Child
  );

EFI_STATUS
A05StartLabConsole (
  IN CONST A05_MEMORY_REPORT  *Report
  );

EFI_STATUS
A05LoadRamKernel (
  OUT EFI_HANDLE  *Child
  );

VOID
A05RemoveRamInitrd (
  VOID
  );

EFI_STATUS
A05BootVirtualLinux (
  IN CONST A05_MEMORY_REPORT  *Report
  );

#endif
