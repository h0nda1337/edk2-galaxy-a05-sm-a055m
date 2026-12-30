// Exercises UEFI services in RAM. No storage protocols or persistent variables.
#include <Uefi.h>
#include <Protocol/LoadedImage.h>
#include <Library/A05DiagnosticLib.h>
#include <Library/BaseMemoryLib.h>

STATIC
EFI_STATUS
CheckMemory (
  IN EFI_BOOT_SERVICES  *Boot
  )
{
  EFI_PHYSICAL_ADDRESS  Address;
  EFI_STATUS            Status;
  EFI_MEMORY_DESCRIPTOR *Map;
  EFI_MEMORY_DESCRIPTOR *Item;
  UINTN                 MapSize;
  UINTN                 Key;
  UINTN                 Stride;
  UINTN                 Offset;
  UINT32                Version;
  BOOLEAN               Found;

  Address = 0;
  Status = Boot->AllocatePages (AllocateAnyPages, EfiLoaderData, 1, &Address);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Map     = NULL;
  MapSize = 0;
  Found   = FALSE;
  Status = Boot->GetMemoryMap (&MapSize, NULL, &Key, &Stride, &Version);
  if ((Status == EFI_BUFFER_TOO_SMALL) && (Stride >= sizeof (*Map)) &&
      (Stride < SIZE_4KB) && (MapSize < SIZE_1MB)) {
    MapSize += 4 * Stride;
    Status = Boot->AllocatePool (EfiLoaderData, MapSize, (VOID **)&Map);
    if (!EFI_ERROR (Status)) {
      Status = Boot->GetMemoryMap (&MapSize, Map, &Key, &Stride, &Version);
      if (!EFI_ERROR (Status) && (Stride >= sizeof (*Map)) && ((MapSize % Stride) == 0)) {
        for (Offset = 0; Offset < MapSize; Offset += Stride) {
          Item = (EFI_MEMORY_DESCRIPTOR *)((UINT8 *)Map + Offset);
          if ((Item->Type == EfiLoaderData) && (Item->PhysicalStart <= Address) &&
              (EFI_SIZE_TO_PAGES (Address - Item->PhysicalStart) < Item->NumberOfPages)) {
            Found = TRUE;
            break;
          }
        }
      }

      Boot->FreePool (Map);
    }
  }

  Status = Boot->FreePages (Address, 1);
  if (!Found || (Address < 0x4E000000ULL) || (Address >= 0x6E000000ULL)) {
    return EFI_COMPROMISED_DATA;
  }

  return Status;
}

STATIC
EFI_STATUS
CheckVariable (
  IN EFI_RUNTIME_SERVICES  *Runtime
  )
{
  STATIC CHAR16  Name[] = L"A05SelfTest";
  UINT32         Input = 0xA0550001;
  UINT32         Output;
  UINT32         Attributes;
  UINTN          Size;
  EFI_STATUS     Status;
  EFI_STATUS     Cleanup;

  Size = sizeof (Output);
  if (Runtime->GetVariable (Name, &gA05SelfTestFileGuid, NULL, &Size, &Output) != EFI_NOT_FOUND) {
    return EFI_ALREADY_STARTED;
  }

  Status = Runtime->SetVariable (Name, &gA05SelfTestFileGuid, EFI_VARIABLE_BOOTSERVICE_ACCESS,
                                 sizeof (Input), &Input);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Size    = sizeof (Output);
  Status  = Runtime->GetVariable (Name, &gA05SelfTestFileGuid, &Attributes, &Size, &Output);
  Cleanup = Runtime->SetVariable (Name, &gA05SelfTestFileGuid, 0, 0, NULL);
  if (EFI_ERROR (Status) || EFI_ERROR (Cleanup) || (Size != sizeof (Output)) ||
      (Attributes != EFI_VARIABLE_BOOTSERVICE_ACCESS) || (Output != Input)) {
    return EFI_DEVICE_ERROR;
  }

  return (Runtime->GetVariable (Name, &gA05SelfTestFileGuid, NULL, &Size, &Output) == EFI_NOT_FOUND)
           ? EFI_SUCCESS : EFI_DEVICE_ERROR;
}

STATIC
EFI_STATUS
CheckTimer (
  IN EFI_BOOT_SERVICES  *Boot
  )
{
  EFI_EVENT   Timer;
  EFI_STATUS  Status;
  UINTN       Index;

  Status = Boot->CreateEvent (EVT_TIMER, TPL_APPLICATION, NULL, NULL, &Timer);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = Boot->SetTimer (Timer, TimerRelative, 300000); // 30 ms
  if (!EFI_ERROR (Status)) {
    Status = Boot->WaitForEvent (1, &Timer, &Index);
  }

  Boot->CloseEvent (Timer);
  return Status;
}

EFI_STATUS
EFIAPI
UefiMain (
  IN EFI_HANDLE        ImageHandle,
  IN EFI_SYSTEM_TABLE  *SystemTable
  )
{
  EFI_BOOT_SERVICES          *Boot;
  EFI_RUNTIME_SERVICES       *Runtime;
  EFI_LOADED_IMAGE_PROTOCOL  *Loaded;
  EFI_STATUS                 Status;
  EFI_TIME                   Time;

  __asm__ __volatile__ ("movz xzr, #0xa05a\n\tmovk xzr, #0xefa1, lsl #16" ::: "memory");
  Boot    = SystemTable->BootServices;
  Runtime = SystemTable->RuntimeServices;
  Status  = Boot->HandleProtocol (ImageHandle, &gEfiLoadedImageProtocolGuid, (VOID **)&Loaded);
  if (EFI_ERROR (Status) || (Loaded->ParentHandle == NULL) ||
      (Loaded->SystemTable != SystemTable) || (Loaded->ImageCodeType != EfiLoaderCode)) {
    return EFI_LOAD_ERROR;
  }

  Status = CheckMemory (Boot);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  __asm__ __volatile__ ("movz xzr, #0xa05b\n\tmovk xzr, #0xefa2, lsl #16" ::: "memory");
  Status = CheckVariable (Runtime);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = Runtime->GetTime (&Time, NULL);
  if (EFI_ERROR (Status) || (Time.Year < 1900) || (Time.Year > 9999)) {
    return EFI_DEVICE_ERROR;
  }

  __asm__ __volatile__ ("movz xzr, #0xa05c\n\tmovk xzr, #0xefa3, lsl #16" ::: "memory");
  Status = CheckTimer (Boot);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  A05PaintStageFromHob (A05StageApplication);
  __asm__ __volatile__ ("movz xzr, #0xa05f\n\tmovk xzr, #0xefa4, lsl #16" ::: "memory");
  return EFI_SUCCESS;
}
