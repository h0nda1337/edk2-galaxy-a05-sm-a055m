// Exercises UEFI services in RAM. No storage protocols or persistent variables.
#include <PiDxe.h>
#include <A05MemoryReport.h>
#include <Library/HobLib.h>
#include <Library/PcdLib.h>
#include <Protocol/LoadedImage.h>
#include <Library/A05DiagnosticLib.h>
#include <Library/BaseMemoryLib.h>

STATIC
EFI_STATUS
RecordMap (
  IN     EFI_MEMORY_DESCRIPTOR  *Map,
  IN     UINTN                  MapSize,
  IN     UINTN                  Stride,
  IN OUT A05_MEMORY_REPORT      *Report
  )
{
  EFI_MEMORY_DESCRIPTOR  *Item;
  A05_MEMORY_ITEM        *Record;
  UINT64                 Pool;
  UINT64                 End;
  UINT64                 Limit;
  UINT64                 Pages;
  UINTN                  Offset;
  BOOLEAN                Found;

  Pool  = Report->Inventory.PoolBase;
  Limit = Pool + Report->Inventory.PoolSize;
  if (FeaturePcdGet (PcdA05LabRam)) {
    Pool  = 0x40000000ULL;
    Limit = 0x140000000ULL;
  }

  if ((Stride < sizeof (*Map)) || (MapSize % Stride != 0) ||
      (MapSize / Stride > A05_MAP_LIMIT) || (Limit <= Pool)) {
    return EFI_BAD_BUFFER_SIZE;
  }

  Pages = 0;
  Found = FALSE;
  for (Offset = 0; Offset < MapSize; Offset += Stride) {
    Item = (EFI_MEMORY_DESCRIPTOR *)((UINT8 *)Map + Offset);
    if ((Item->PhysicalStart < Pool) || (Item->PhysicalStart >= Limit) ||
        ((Item->PhysicalStart & EFI_PAGE_MASK) != 0) || (Item->NumberOfPages == 0) ||
        (Item->NumberOfPages > (Limit - Item->PhysicalStart) / EFI_PAGE_SIZE)) {
      return EFI_COMPROMISED_DATA;
    }

    End = Item->PhysicalStart + EFI_PAGES_TO_SIZE (Item->NumberOfPages);
    if ((Item->Type == EfiLoaderData) && (Item->PhysicalStart <= Report->TestPage) &&
        (Report->TestPage < End)) {
      Found = TRUE;
    }

    if (Item->Type == EfiConventionalMemory) {
      Report->FreePages += Item->NumberOfPages;
      Report->LargestFree = MAX (Report->LargestFree, Item->NumberOfPages);
    }

    Pages += Item->NumberOfPages;
    Record = &Report->Map[Report->Count++];
    Record->Start = Item->PhysicalStart;
    Record->Pages = Item->NumberOfPages;
    Record->Type  = Item->Type;
  }

  if (!Found || (Report->FreePages == 0) ||
      (FeaturePcdGet (PcdA05LabRam)
       ? ((EFI_PAGES_TO_SIZE (Pages) <= Report->Inventory.PoolSize) ||
          (EFI_PAGES_TO_SIZE (Pages) > Report->Inventory.DeclaredBytes))
       : (EFI_PAGES_TO_SIZE (Pages) != Report->Inventory.PoolSize))) {
    return EFI_COMPROMISED_DATA;
  }

  Report->Signature = A05_REPORT_SIGNATURE;
  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
CheckMemory (
  IN EFI_BOOT_SERVICES  *Boot,
  IN EFI_HANDLE         Parent
  )
{
  A05_MEMORY_REPORT      *Report;
  VOID                   *Hob;
  EFI_PHYSICAL_ADDRESS   Address;
  EFI_STATUS             Status;
  EFI_STATUS             Cleanup;
  EFI_MEMORY_DESCRIPTOR  *Map;
  UINTN                  MapSize;
  UINTN                  Key;
  UINTN                  Stride;
  UINT32                 Version;

  Hob = GetFirstGuidHob (&gA05MemoryInventoryGuid);
  if ((Hob == NULL) || (GET_GUID_HOB_DATA_SIZE (Hob) != sizeof (A05_MEMORY_INVENTORY))) {
    return EFI_NOT_FOUND;
  }

  Status = Boot->HandleProtocol (Parent, &gA05MemoryReportProtocolGuid, (VOID **)&Report);
  if (EFI_ERROR (Status) || (Report == NULL)) {
    return EFI_NOT_FOUND;
  }

  ZeroMem (Report, sizeof (*Report));
  CopyMem (&Report->Inventory, GET_GUID_HOB_DATA (Hob), sizeof (Report->Inventory));
  Address = 0;
  Status = Boot->AllocatePages (AllocateAnyPages, EfiLoaderData, 1, &Address);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Report->TestPage = Address;
  if (FeaturePcdGet (PcdA05LabRam)) {
    // Probe only the page returned by AllocatePages. QEMU checks the
    // address and its mapping independently, including above 4 GiB.
    volatile UINT64  *Words;
    UINTN            Index;

    Words = (volatile UINT64 *)(UINTN)Address;
    for (Index = 0; Index < EFI_PAGE_SIZE / sizeof (*Words); Index++) {
      Words[Index] = 0xA0554D454D000000ULL ^ Address ^ Index;
    }

    for (Index = 0; Index < EFI_PAGE_SIZE / sizeof (*Words); Index++) {
      if (Words[Index] != (0xA0554D454D000000ULL ^ Address ^ Index)) {
        Boot->FreePages (Address, 1);
        return EFI_DEVICE_ERROR;
      }
    }
  }

  Map     = NULL;
  MapSize = 0;
  Status  = Boot->GetMemoryMap (&MapSize, NULL, &Key, &Stride, &Version);
  if ((Status == EFI_BUFFER_TOO_SMALL) && (Stride >= sizeof (*Map)) &&
      (Stride < SIZE_4KB) && (MapSize < SIZE_1MB)) {
    MapSize += 4 * Stride;
    Status = Boot->AllocatePool (EfiLoaderData, MapSize, (VOID **)&Map);
    if (!EFI_ERROR (Status)) {
      Status = Boot->GetMemoryMap (&MapSize, Map, &Key, &Stride, &Version);
      if (!EFI_ERROR (Status)) {
        Status = RecordMap (Map, MapSize, Stride, Report);
      }

      Boot->FreePool (Map);
    }
  } else if (!EFI_ERROR (Status)) {
    Status = EFI_COMPROMISED_DATA;
  }

  Cleanup = Boot->FreePages (Address, 1);
  return EFI_ERROR (Status) ? Status : Cleanup;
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

  Status = CheckMemory (Boot, Loaded->ParentHandle);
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
