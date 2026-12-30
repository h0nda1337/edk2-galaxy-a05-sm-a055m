// Boot a Linux EFI application from the QEMU file system or the separate
// lab build with both inputs already in reserved guest RAM.
#include "Bds.h"
#include <A05LabLogs.h>
#include <Library/PrintLib.h>
#include <Library/PcdLib.h>
#include <Guid/Fdt.h>
#include <Guid/PlatformHasDeviceTree.h>
#include <Guid/QemuKernelLoaderFsMedia.h>
#include <Protocol/LoadedImage.h>
#include <Library/BaseMemoryLib.h>
#include <Library/DevicePathLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>

STATIC
EFI_DEVICE_PATH_PROTOCOL *
FindKernel (
  VOID
  )
{
  EFI_HANDLE                *Handles;
  EFI_DEVICE_PATH_PROTOCOL  *Path;
  EFI_DEVICE_PATH_PROTOCOL  *Result;
  UINTN                     Count;
  UINTN                     Index;
  EFI_STATUS                Status;

  Result = NULL;
  Status = gBS->LocateHandleBuffer (ByProtocol, &gEfiSimpleFileSystemProtocolGuid, NULL, &Count, &Handles);
  if (EFI_ERROR (Status)) {
    return NULL;
  }

  for (Index = 0; Index < Count; Index++) {
    Path = DevicePathFromHandle (Handles[Index]);
    if ((Path != NULL) && (DevicePathType (Path) == MEDIA_DEVICE_PATH) &&
        (DevicePathSubType (Path) == MEDIA_VENDOR_DP) &&
        (DevicePathNodeLength (Path) == sizeof (VENDOR_DEVICE_PATH)) &&
        CompareGuid (&((VENDOR_DEVICE_PATH *)Path)->Guid, &gQemuKernelLoaderFsMediaGuid) &&
        IsDevicePathEnd (NextDevicePathNode (Path))) {
      Result = FileDevicePath (Handles[Index], L"kernel");
      break;
    }
  }

  gBS->FreePool (Handles);
  return Result;
}

STATIC
VOID
EFIAPI
LinuxExit (
  IN EFI_EVENT  Event,
  IN VOID       *Context
  )
{
  (VOID)Event;
  (VOID)Context;
  __asm__ __volatile__ ("movz xzr, #0xa06d\n\tmovk xzr, #0xc01d, lsl #16" ::: "memory");
}

STATIC
BOOLEAN
CheckLogMap (
  IN CONST A05_MEMORY_REPORT  *Report
  )
{
  CONST A05_MEMORY_ITEM  *Item;
  UINT64                 Start;
  UINT64                 End;
  UINT64                 Cursor;
  UINT64                 Limit;
  UINT64                 Reserved;
  UINT64                 Logs;
  UINTN                  Index;
  UINTN                  Log;
  CHAR16                 Line[96];

  if ((Report->Count == 0) || (Report->Count > A05_MAP_LIMIT)) {
    return FALSE;
  }

  Reserved = 0;
  Logs     = 0;
  for (Index = 0; Index < Report->Count; Index++) {
    Item = &Report->Map[Index];
    if (Item->Type == EfiReservedMemoryType) {
      Reserved += Item->Pages;
    }
  }

  // Validate coverage even when EFI merges adjacent buffers into one
  // descriptor. A mapped log may never belong to conventional memory.
  for (Log = 0; Log < ARRAY_SIZE (mA05Logs); Log++) {
    Cursor = mA05Logs[Log].Base;
    Limit  = Cursor + mA05Logs[Log].Size;
    while (Cursor < Limit) {
      for (Index = 0; Index < Report->Count; Index++) {
        Item  = &Report->Map[Index];
        Start = Item->Start;
        End   = Start + EFI_PAGES_TO_SIZE (Item->Pages);
        if ((Start <= Cursor) && (Cursor < End)) {
          break;
        }
      }

      if ((Index == Report->Count) || (Item->Type != EfiBootServicesData)) {
        return FALSE;
      }

      Cursor = MIN (End, Limit);
    }

    Logs += EFI_SIZE_TO_PAGES (mA05Logs[Log].Size);
  }

  UnicodeSPrint (Line, sizeof (Line), L"A05 map  %Lu free  %Lu reserved  %Lu log pages\r\n",
                 Report->FreePages, Reserved, Logs);
  gST->ConOut->OutputString (gST->ConOut, Line);
  return TRUE;
}

EFI_STATUS
A05BootVirtualLinux (
  IN CONST A05_MEMORY_REPORT  *Report
  )
{
  STATIC CHAR16             Options[] =
    L"earlycon=pl011,0x09000000 console=ttyAMA0,115200 loglevel=7 rdinit=/init";
  EFI_DEVICE_PATH_PROTOCOL  *Path;
  EFI_HANDLE                Platform;
  EFI_HANDLE                Child;
  EFI_LOADED_IMAGE_PROTOCOL *Loaded;
  EFI_EVENT                 Event;
  EFI_STATUS                Status;
  VOID                      *Tree;

  if (!CheckLogMap (Report)) {
    return EFI_COMPROMISED_DATA;
  }

  Platform = NULL;
  Status = gBS->InstallMultipleProtocolInterfaces (
                  &Platform, &gEdkiiPlatformHasDeviceTreeGuid, NULL, NULL
                  );
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = EfiGetSystemConfigurationTable (&gFdtTableGuid, &Tree);
  if (EFI_ERROR (Status) || (Tree == NULL)) {
    return EFI_NOT_FOUND;
  }

  Status = EfiEventGroupSignal (&gEfiEndOfDxeEventGroupGuid);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Path = NULL;
  if (FeaturePcdGet (PcdA05LabRamBoot)) {
    gST->ConOut->OutputString (gST->ConOut, L"A05 BDS  EFI kernel in RAM, LK initrd at 0x47c80000.\r\n");
  } else {
    Path = FindKernel ();
    if (Path == NULL) {
      return EFI_NOT_FOUND;
    }

    gST->ConOut->OutputString (gST->ConOut, L"A05 BDS  Loading the AArch64 EFI kernel from QEMU.\r\n");
  }

  __asm__ __volatile__ ("movz xzr, #0xa06b\n\tmovk xzr, #0xc01b, lsl #16" ::: "memory");
  Child = NULL;
  if (FeaturePcdGet (PcdA05LabRamBoot)) {
    Status = A05LoadRamKernel (&Child);
  } else {
    Status = gBS->LoadImage (FALSE, gImageHandle, Path, NULL, 0, &Child);
    gBS->FreePool (Path);
  }

  if (EFI_ERROR (Status)) {
    if (Child != NULL) {
      gBS->UnloadImage (Child);
    }

    return Status;
  }

  Status = gBS->HandleProtocol (Child, &gEfiLoadedImageProtocolGuid, (VOID **)&Loaded);
  if (!EFI_ERROR (Status)) {
    Status = gBS->CreateEvent (EVT_SIGNAL_EXIT_BOOT_SERVICES, TPL_NOTIFY, LinuxExit, NULL, &Event);
  }

  if (EFI_ERROR (Status)) {
    if (FeaturePcdGet (PcdA05LabRamBoot)) {
      A05RemoveRamInitrd ();
    }

    gBS->UnloadImage (Child);
    return Status;
  }

  Loaded->LoadOptions = Options;
  Loaded->LoadOptionsSize = sizeof (Options);
  EfiSignalEventReadyToBoot ();
  __asm__ __volatile__ ("movz xzr, #0xa06c\n\tmovk xzr, #0xc01c, lsl #16" ::: "memory");
  Status = gBS->StartImage (Child, NULL, NULL);
  if (FeaturePcdGet (PcdA05LabRamBoot)) {
    A05RemoveRamInitrd ();
  }

  gBS->CloseEvent (Event);
  return Status;
}
