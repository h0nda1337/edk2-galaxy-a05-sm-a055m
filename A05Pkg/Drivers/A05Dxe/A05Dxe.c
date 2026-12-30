#include <Uefi.h>
#include <Library/BaseLib.h>
#include <Library/A05DiagnosticLib.h>
#include <Library/ArmLib.h>
#include <Library/PcdLib.h>
#include <Library/SerialPortLib.h>
#ifdef A05_EMMC_DIAGNOSTIC
#include "ReadTest.h"
#endif

EFI_STATUS
EFIAPI
A05DxeEntry (
  IN EFI_HANDLE        ImageHandle,
  IN EFI_SYSTEM_TABLE  *SystemTable
  )
{
  STATIC UINT8  Message[] = "A05 EDK II DXE driver dispatched\r\n";

  (VOID)ImageHandle;
  (VOID)SystemTable;
  // No-op signature for instruction tracing on machines without the UART.
  __asm__ __volatile__ ("movz xzr, #0xa05d\n\tmovk xzr, #0xd0e1, lsl #16");
  A05PaintStageFromHob (A05StageDxe);
  SerialPortWrite (Message, sizeof (Message) - 1);
  // Also observable when a missing or inconsistent display suppresses output.
  __asm__ __volatile__ ("movz xzr, #0xa05e\n\tmovk xzr, #0xd0e2, lsl #16" ::: "memory");
  if (FeaturePcdGet (PcdA05BootServices)) {
    return EFI_SUCCESS;
  }

#ifdef A05_EMMC_DIAGNOSTIC
  A05RunReadTest ();
  __asm__ __volatile__ ("movz xzr, #0xa081\n\tmovk xzr, #0xd511, lsl #16" ::: "memory");
#endif

  // The minimal diagnostic intentionally stops before any interrupt setup.
  for (;;) {
    ArmCallWFE ();
  }
}
