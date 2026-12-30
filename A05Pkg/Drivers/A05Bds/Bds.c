// Boot exactly one application from the in-memory firmware volume.
// Never enumerate storage or external boot targets.
#include <PiDxe.h>
#include <A05MemoryReport.h>
#include <Protocol/Bds.h>
#include <Library/ArmLib.h>
#include <Library/DxeServicesLib.h>
#include <Library/UefiBootServicesTableLib.h>

STATIC EFI_HANDLE  mImageHandle;
STATIC A05_MEMORY_REPORT  mReport;

STATIC
EFI_STATUS
CheckArchitecturalProtocols (
  VOID
  )
{
  STATIC EFI_GUID *CONST Required[] = {
    &gEfiSecurityArchProtocolGuid,
    &gEfiCpuArchProtocolGuid,
    &gEfiMetronomeArchProtocolGuid,
    &gEfiTimerArchProtocolGuid,
    &gEfiBdsArchProtocolGuid,
    &gEfiWatchdogTimerArchProtocolGuid,
    &gEfiRuntimeArchProtocolGuid,
    &gEfiVariableArchProtocolGuid,
    &gEfiVariableWriteArchProtocolGuid,
    &gEfiCapsuleArchProtocolGuid,
    &gEfiMonotonicCounterArchProtocolGuid,
    &gEfiResetArchProtocolGuid,
    &gEfiRealTimeClockArchProtocolGuid,
  };
  UINTN       Index;
  EFI_HANDLE  Handle;
  UINTN       Size;
  EFI_STATUS  Status;

  // Some protocols deliberately have a NULL interface. Check handles, not
  // interface pointers. All of these architectural protocols are singletons.
  for (Index = 0; Index < ARRAY_SIZE (Required); Index++) {
    Size = sizeof (Handle);
    Status = gBS->LocateHandle (ByProtocol, Required[Index], NULL, &Size, &Handle);
    if (EFI_ERROR (Status) || (Size != sizeof (Handle))) {
      return EFI_NOT_READY;
    }
  }

  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
StartDiagnostic (
  VOID
  )
{
  VOID        *Image;
  UINTN       Size;
  EFI_HANDLE  Child;
  EFI_STATUS  Status;

  Status = CheckArchitecturalProtocols ();
  if (EFI_ERROR (Status)) {
    return Status;
  }

  __asm__ __volatile__ ("movz xzr, #0xa056\n\tmovk xzr, #0xbd52, lsl #16" ::: "memory");
  Status = GetSectionFromAnyFv (&gA05SelfTestFileGuid, EFI_SECTION_PE32, 0, &Image, &Size);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Child = NULL;
  Status = gBS->LoadImage (FALSE, mImageHandle, NULL, Image, Size, &Child);
  gBS->FreePool (Image);
  if (EFI_ERROR (Status)) {
    if (Child != NULL) {
      gBS->UnloadImage (Child);
    }

    return Status;
  }

  __asm__ __volatile__ ("movz xzr, #0xa057\n\tmovk xzr, #0xbd53, lsl #16" ::: "memory");
  return gBS->StartImage (Child, NULL, NULL);
}

STATIC
VOID
EFIAPI
A05Boot (
  IN EFI_BDS_ARCH_PROTOCOL  *This
  )
{
  EFI_STATUS  Status;

  (VOID)This;
  __asm__ __volatile__ ("movz xzr, #0xa055\n\tmovk xzr, #0xbd51, lsl #16" ::: "memory");
  Status = StartDiagnostic ();
  if ((Status == EFI_SUCCESS) && (mReport.Signature == A05_REPORT_SIGNATURE)) {
    ArmDisableInterrupts ();
    // Keep the report address in a preserved register at the final park.
    // A debugger can inspect it without any fixed physical mailbox.
    __asm__ __volatile__ (
      "mov x19, %0\n\t"
      "movz xzr, #0xa058\n\tmovk xzr, #0xbd54, lsl #16\n\t"
      "1: wfe\n\tb 1b" :: "r" (&mReport) : "x19", "memory");
  } else {
    __asm__ __volatile__ ("mov x9, %0\n\tmovz xzr, #0xa059\n\tmovk xzr, #0xbad0, lsl #16"
                          :: "r" (Status) : "x9", "memory");
  }

  for (;;) {
    ArmCallWFE ();
  }
}

EFI_STATUS
EFIAPI
A05InstallBds (
  IN EFI_HANDLE        ImageHandle,
  IN EFI_SYSTEM_TABLE  *SystemTable
  )
{
  STATIC EFI_BDS_ARCH_PROTOCOL  Protocol = { A05Boot };

  (VOID)SystemTable;
  mImageHandle = ImageHandle;
  return gBS->InstallMultipleProtocolInterfaces (
                &ImageHandle,
                &gA05MemoryReportProtocolGuid, &mReport,
                &gEfiBdsArchProtocolGuid, &Protocol,
                NULL
                );
}
