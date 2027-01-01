#ifndef A05_VIRTUAL_OVERLAY
#error Select a virtual fixture with tools/build_windows_board.py
#endif

// ACPI and read-only boot services for two QEMU-only Windows fixtures.
// No access to the handset storage controller.
#include "Bds.h"
EFI_STATUS A05InstallVirtualPio (VOID);
VOID A05ExitPio (VOID);
#include <Protocol/BlockIo.h>
#include <Protocol/LoadedImage.h>
#include <Protocol/PartitionInfo.h>
#include <Protocol/SimpleFileSystem.h>
#include <Guid/EventGroup.h>

#include <Guid/PlatformHasDeviceTree.h>
#include <Guid/FileInfo.h>
#include <Guid/Acpi.h>
#include <Guid/Gpt.h>
#include <Library/BaseMemoryLib.h>
#include <Library/DevicePathLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/FileHandleLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>

#include <IndustryStandard/Acpi65.h>
#include <Library/BaseLib.h>
#include <Protocol/AcpiTable.h>
#include "BoardTables.h"

STATIC
EFI_STATUS
InstallBoardTables (VOID)
{
  EFI_ACPI_TABLE_PROTOCOL *Protocol;
  EFI_STATUS Status;
  UINTN Key;
  UINTN Index;
  UINT64 Frequency;
  struct { VOID *Bytes; UINTN Size; } Tables[] = {
    {mBoardDsdt, sizeof (mBoardDsdt)},
    {mBoardFadt, sizeof (mBoardFadt)},
    {mBoardMadt, sizeof (mBoardMadt)},
    {mBoardGtdt, sizeof (mBoardGtdt)}
  };

  __asm__ volatile ("mrs %0, cntfrq_el0" : "=r" (Frequency));
  Print (L"A05 LAB CNTFRQ %Lu Hz\r\n", Frequency);
  if (Frequency != 13000000) {
    return EFI_UNSUPPORTED;
  }
  Status = gBS->LocateProtocol (&gEfiAcpiTableProtocolGuid, NULL, (VOID **)&Protocol);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  for (Index = 0; Index < ARRAY_SIZE (Tables); ++Index) {
    if (CalculateSum8 (Tables[Index].Bytes, Tables[Index].Size) != 0) {
      return EFI_CRC_ERROR;
    }
    Status = Protocol->InstallAcpiTable (Protocol, Tables[Index].Bytes, Tables[Index].Size, &Key);
    if (EFI_ERROR (Status)) {
      return Status;
    }
  }
#if A05_VIRTUAL_OVERLAY
  Print (L"A05 LAB ACPI from stock DTB, DSDT FADT MADT GTDT, no PCI, LABM0002\r\n");
#else
  Print (L"A05 LAB ACPI from stock DTB, DSDT FADT MADT GTDT, no PCI, LABM0001\r\n");
#endif
  return EFI_SUCCESS;
}


// All ACPI objects in this virtual machine must be within its RAM window.
STATIC
BOOLEAN
LabRange (UINT64 Address, UINT32 Length)
{
  return (Address >= 0x40380000ULL) && (Length > 0) && (Length < SIZE_1MB) &&
         (Address <= 0x140000000ULL - Length);
}

STATIC
BOOLEAN
TableValid (CONST EFI_ACPI_DESCRIPTION_HEADER *H)
{
  return LabRange ((UINTN)H, sizeof (*H)) && (H->Length >= sizeof (*H)) &&
         LabRange ((UINTN)H, H->Length) &&
         (CalculateSum8 ((CONST UINT8 *)H, H->Length) == 0);
}

STATIC
BOOLEAN
LabInterrupts (CONST EFI_ACPI_DESCRIPTION_HEADER *H)
{
  UINT32 Offset;
  UINT32 CPUs = 0;
  UINTN Dist = 0;
  UINTN Redist = 0;
  CONST UINT8 *Entry;
  CONST EFI_ACPI_6_5_GIC_DISTRIBUTOR_STRUCTURE *GicD;
  CONST EFI_ACPI_6_5_GICR_STRUCTURE *GicR;
  CONST EFI_ACPI_6_5_GIC_STRUCTURE *Cpu;

  Offset = sizeof (EFI_ACPI_6_5_MULTIPLE_APIC_DESCRIPTION_TABLE_HEADER);
  while (Offset < H->Length) {
    Entry = (CONST UINT8 *)H + Offset;
    if (H->Length - Offset < 2 || Entry[1] < 2 || Entry[1] > H->Length - Offset) {
      return FALSE;
    }
    if (Entry[0] == EFI_ACPI_6_5_GICD) {
      GicD = (CONST VOID *)Entry;
      if ((Entry[1] < sizeof (*GicD)) || (GicD->PhysicalBaseAddress != 0x0c000000) ||
          (GicD->GicVersion != 3)) {
        return FALSE;
      }
      Dist++;
    } else if (Entry[0] == EFI_ACPI_6_5_GICR) {
      GicR = (CONST VOID *)Entry;
      if (Entry[1] < sizeof (*GicR) || GicR->DiscoveryRangeBaseAddress != 0x0c040000 ||
          GicR->DiscoveryRangeLength != SIZE_2MB) {
        return FALSE;
      }
      Redist++;
    } else if (Entry[0] == EFI_ACPI_6_5_GIC) {
      Cpu = (CONST VOID *)Entry;
      if (Entry[1] < OFFSET_OF (EFI_ACPI_6_5_GIC_STRUCTURE, MPIDR) + sizeof (UINT64) ||
          Cpu->MPIDR != ((UINT64)CPUs << 8) || (Cpu->Flags & EFI_ACPI_6_5_GIC_ENABLED) == 0) {
        return FALSE;
      }
      CPUs++;
    }
    Offset += Entry[1];
  }
  Print (L"A05 LAB ACPI vCPUs %u GICv3 0C000000 / 0C040000\r\n", CPUs);
  Print (L"A05 LAB MPIDR checked against stock 000 100 200 300 400 500 600 700\r\n");
  return (Dist == 1 && Redist == 1 && CPUs == 8);
}

STATIC
EFI_STATUS
ValidateAcpi (EFI_ACPI_6_5_ROOT_SYSTEM_DESCRIPTION_POINTER *Rsdp)
{
  CONST EFI_ACPI_DESCRIPTION_HEADER *Xsdt;
  CONST EFI_ACPI_DESCRIPTION_HEADER *H;
  CONST EFI_ACPI_6_5_FIXED_ACPI_DESCRIPTION_TABLE *Fadt;
  CONST EFI_ACPI_6_5_GENERIC_TIMER_DESCRIPTION_TABLE *Gtdt;
  CONST EFI_ACPI_DESCRIPTION_HEADER *Dsdt;
  UINT32 Pos;
  UINT32 Count;
  UINT32 Bit;
  UINT32 Flags = 0;
  UINT64 Addr;
  if (!LabRange ((UINTN)Rsdp, sizeof (*Rsdp)) ||
      Rsdp->Signature != EFI_ACPI_6_5_ROOT_SYSTEM_DESCRIPTION_POINTER_SIGNATURE ||
      Rsdp->Revision < 2 || Rsdp->Length != sizeof (*Rsdp) ||
      CalculateSum8 ((CONST UINT8 *)Rsdp, 20) != 0 ||
      CalculateSum8 ((CONST UINT8 *)Rsdp, Rsdp->Length) != 0) {
    return EFI_CRC_ERROR;
  }
  Xsdt = (CONST VOID *)(UINTN)Rsdp->XsdtAddress;
  if (!TableValid (Xsdt) ||
      Xsdt->Signature != EFI_ACPI_6_5_EXTENDED_SYSTEM_DESCRIPTION_TABLE_SIGNATURE ||
      (Xsdt->Length - sizeof (*Xsdt)) % 8 != 0) {
    return EFI_CRC_ERROR;
  }
  Count = (Xsdt->Length - sizeof (*Xsdt)) / 8;
  if (Count != 3) {
    return EFI_COMPROMISED_DATA;
  }
  for (Pos = 0; Pos < Count; ++Pos) {
    CopyMem (&Addr, (CONST UINT8 *)(Xsdt + 1) + Pos * 8, sizeof (Addr));
    H = (CONST VOID *)(UINTN)Addr;
    if (!TableValid (H)) {
      return EFI_CRC_ERROR;
    }
    Bit = 0;
    switch (H->Signature) {
      case EFI_ACPI_6_5_MULTIPLE_APIC_DESCRIPTION_TABLE_SIGNATURE:
        if (H->Length != sizeof (mBoardMadt) || CompareMem (mBoardMadt, H, H->Length) != 0 ||
            !LabInterrupts (H)) {
          return EFI_UNSUPPORTED;
        }
        Bit = BIT0;
        break;
      case EFI_ACPI_6_5_FIXED_ACPI_DESCRIPTION_TABLE_SIGNATURE:
        Fadt = (CONST VOID *)H;
        if (H->Length != sizeof (mBoardFadt) || (Fadt->Flags & BIT20) == 0 ||
            Fadt->ArmBootArch != EFI_ACPI_6_5_ARM_PSCI_COMPLIANT) {
          return EFI_UNSUPPORTED;
        }
        Dsdt = (CONST VOID *)(UINTN)Fadt->XDsdt;
        if (!TableValid (Dsdt) || Dsdt->Length != sizeof (mBoardDsdt) ||
            CompareMem (mBoardDsdt, Dsdt, sizeof (mBoardDsdt)) != 0) {
          return EFI_COMPROMISED_DATA;
        }
        Print (L"A05 LAB ACPI PSCI SMC\r\n");
        Bit = BIT1;
        break;
      case EFI_ACPI_6_5_GENERIC_TIMER_DESCRIPTION_TABLE_SIGNATURE:
        Gtdt = (CONST VOID *)H;
        if (H->Length < OFFSET_OF (EFI_ACPI_6_5_GENERIC_TIMER_DESCRIPTION_TABLE, NonSecurePL2TimerGSIV) + 4 ||
            Gtdt->NonSecurePL1TimerGSIV != 30 || Gtdt->VirtualTimerGSIV != 27 ||
            H->Length != sizeof (mBoardGtdt) || CompareMem (mBoardGtdt, H, H->Length) != 0) {
          return EFI_UNSUPPORTED;
        }
        Bit = BIT2;
        break;
      default:
        return EFI_UNSUPPORTED;
    }
    if ((Flags & Bit) != 0) {
      return EFI_COMPROMISED_DATA;
    }
    Flags |= Bit;
  }
  Print (L"A05 LAB ACPI table count %u checked mask %x\r\n", Count, Flags);
  return Flags == 7 ? EFI_SUCCESS : EFI_NOT_FOUND;
}
// QEMU-specific platform invariants. No board registers are probed.
STATIC
EFI_STATUS
ValidateMemory (VOID)
{
  EFI_MEMORY_DESCRIPTOR *Map;
  EFI_MEMORY_DESCRIPTOR *D;
  UINTN Key;
  UINTN Len = 0;
  UINTN Stride;
  UINTN Index;
  UINT32 Vers;
  UINT64 Limit;
  BOOLEAN First = FALSE;
  EFI_STATUS Status;

  if (gBS->GetMemoryMap (&Len, NULL, &Key, &Stride, &Vers) != EFI_BUFFER_TOO_SMALL) {
    return EFI_DEVICE_ERROR;
  }
  Len += 4096;
  Map = AllocatePool (Len);
  if (Map == NULL) {
    return EFI_OUT_OF_RESOURCES;
  }
  Status = gBS->GetMemoryMap (&Len, Map, &Key, &Stride, &Vers);
  if (EFI_ERROR (Status)) {
    FreePool (Map);
    return Status;
  }
  if (Stride < sizeof (*Map) || Len % Stride != 0) {
    FreePool (Map);
    return EFI_COMPROMISED_DATA;
  }
  for (Index = 0; Index < Len; Index += Stride) {
    D = (EFI_MEMORY_DESCRIPTOR *)((UINT8 *)Map + Index);
    if (D->NumberOfPages > ((MAX_UINT64 - D->PhysicalStart) >> EFI_PAGE_SHIFT)) {
      Status = EFI_COMPROMISED_DATA;
      break;
    }
    Limit = D->PhysicalStart + EFI_PAGES_TO_SIZE (D->NumberOfPages);
    if (D->Type == EfiReservedMemoryType && D->PhysicalStart <= 0x40000000ULL &&
        Limit >= 0x40380000ULL) {
      First = TRUE;
    }
    if ((D->Type == EfiConventionalMemory) &&
        (((D->Attribute & EFI_MEMORY_WB) == 0) || D->PhysicalStart < 0x40380000ULL ||
         Limit > 0x140000000ULL)) {
      Status = EFI_COMPROMISED_DATA;
      break;
    }
  }
  FreePool (Map);
  return First ? Status : EFI_COMPROMISED_DATA;
}

STATIC
VOID
EFIAPI
ExitLab (
  IN EFI_EVENT  Event,
  IN VOID       *Context
  )
{
  // Only the virtual PL011 exists at this address in the lab profile.
  CONST CHAR8 *Ptr = "A05 LAB EXIT BOOT SERVICES\r\n";
  (VOID)Event;
  (VOID)Context;
  A05ExitPio ();
  while (*Ptr != 0) {
    *(volatile UINT32 *)(UINTN)0x09000000 = (UINT32)*Ptr++;
  }
}

STATIC
EFI_STATUS
ConnectPioLab (VOID)
{
  EFI_STATUS Status;

  Status = A05InstallVirtualPio ();
  Print (L"A05 LAB read-only PIO %r\r\n", Status);
  return Status;
}

STATIC
EFI_STATUS
#if A05_VIRTUAL_OVERLAY
CheckLabNtfs (EFI_BLOCK_IO_PROTOCOL *Disk)
{
  STATIC CONST EFI_GUID MsftBasic = {
    0xebd0a0a2, 0xb9e5, 0x4433, {0x87,0xc0,0x68,0xb6,0xb7,0x26,0x99,0xc7}
  };
  STATIC CONST EFI_GUID MsftReserved = {
    0xe3c9e316, 0x0b5c, 0x4db8, {0x81,0x7d,0xf9,0x2d,0xf0,0x02,0x15,0xae}
  };
  UINT8 *Bytes;
  EFI_STATUS Status;
  EFI_PARTITION_ENTRY *P;
  UINTN Align;
  UINTN Index;
  UINTN Test;
  STATIC CONST UINT32 Boundary[] = { 50898944, 122140664 };
  STATIC CONST UINT8 Pattern[] = {0xa5, 0x5a};

  Align = Disk->Media->IoAlign;
  if (Disk->Media->BlockSize != 512 || Disk->Media->LastBlock != 122142719 ||
      Align > EFI_PAGE_SIZE || !Disk->Media->ReadOnly) {
    return EFI_UNSUPPORTED;
  }
  Bytes = AllocatePages (1);
  if (Bytes == NULL) {
    return EFI_OUT_OF_RESOURCES;
  }
  // Check the first and last sector of a protected test gap. The markers
  // belong only to this disposable layout and never exist on the A05.
  for (Test = 0; Test < ARRAY_SIZE (Boundary); ++Test) {
    Status = Disk->ReadBlocks (Disk, Disk->Media->MediaId, Boundary[Test], 512, Bytes);
    if (EFI_ERROR (Status)) {
      goto End;
    }
    for (Index = 0; Index < 512; ++Index) {
      if (Bytes[Index] != Pattern[Test]) {
        Status = EFI_VOLUME_CORRUPTED;
        goto End;
      }
    }
  }
  Print (L"A05 LAB two external markers intact\r\n");
  Status = Disk->ReadBlocks (Disk, Disk->Media->MediaId, 2, 512, Bytes);
  if (EFI_ERROR (Status)) {
    goto End;
  }
  // The standard partition driver also validates the GPT before exposing the ESP.
  P = (EFI_PARTITION_ENTRY *)Bytes;
  if (!CompareGuid (&P[0].PartitionTypeGUID, &gEfiPartTypeSystemPartGuid) ||
      P[0].StartingLBA != 2048 || P[0].EndingLBA != 534527 ||
      !CompareGuid (&P[1].PartitionTypeGUID, &MsftReserved) ||
      P[1].StartingLBA != 534528 || P[1].EndingLBA != 567295 ||
      !CompareGuid (&P[2].PartitionTypeGUID, &MsftBasic) ||
      P[2].StartingLBA != 567296 || P[2].EndingLBA != 50898943 ||
      !IsZeroBuffer (&P[3].PartitionTypeGUID, sizeof (EFI_GUID))) {
    Status = EFI_VOLUME_CORRUPTED;
    goto End;
  }
  Status = Disk->ReadBlocks (Disk, Disk->Media->MediaId, 567296, 512, Bytes);
  if (!EFI_ERROR (Status)) {
    if (CompareMem (Bytes + 3, "NTFS    ", 8) != 0 || Bytes[11] != 0 || Bytes[12] != 2 ||
        Bytes[13] != 8 || ReadUnaligned64 ((UINT64 *)(Bytes + 40)) != 50331647ULL ||
        Bytes[510] != 0x55 || Bytes[511] != 0xAA) {
      Status = EFI_VOLUME_CORRUPTED;
    }
  }
End:
  FreePages (Bytes, 1);
  Print (L"A05 LAB NTFS at 567296 %r\r\n", Status);
  return Status;
}

STATIC
EFI_STATUS
#endif
OpenLabDisk (
  OUT EFI_HANDLE *Volume
  )
{
  EFI_HANDLE                   *Handles;
  EFI_PARTITION_INFO_PROTOCOL  *Part;
  EFI_BLOCK_IO_PROTOCOL        *Block;
  EFI_STATUS                    Status;
  UINTN                         Count;
  UINTN                         Index;
  UINTN                         Devices;
  *Volume = NULL;
  Devices = 0;
  Status = gBS->LocateHandleBuffer (ByProtocol, &gEfiBlockIoProtocolGuid, NULL, &Count, &Handles);
  Print (L"A05 LAB block handles %r\r\n", Status);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  for (Index = 0; Index < Count; ++Index) {
    Status = gBS->HandleProtocol (Handles[Index], &gEfiBlockIoProtocolGuid, (VOID **)&Block);
    if (EFI_ERROR (Status)) {
      FreePool (Handles);
      return Status;
    }
    if (!Block->Media->LogicalPartition) {
      ++Devices;
      Print (L"A05 LAB device %Lu blocks of %u\r\n", Block->Media->LastBlock + 1, Block->Media->BlockSize);
      if (!Block->Media->MediaPresent || Block->Media->BlockSize != 512 ||
#if A05_VIRTUAL_OVERLAY
          EFI_ERROR (CheckLabNtfs (Block))) {
#else
          Block->Media->LastBlock != 122142720U - 1) {
#endif
        FreePool (Handles);
        return EFI_UNSUPPORTED;
      }
    }
  }
  FreePool (Handles);
  if (Devices != 1) {
    return EFI_UNSUPPORTED;
  }
  Status = gBS->LocateHandleBuffer (ByProtocol, &gEfiSimpleFileSystemProtocolGuid, NULL, &Count, &Handles);
  if (EFI_ERROR (Status)) {
    Print (L"A05 LAB FAT %r\r\n", Status);
    return Status;
  }
  *Volume = Handles[0];
  FreePool (Handles);
  if (Count != 1) {
    return EFI_UNSUPPORTED;
  }
  Status = gBS->HandleProtocol (*Volume, &gEfiPartitionInfoProtocolGuid, (VOID **)&Part);
  if (EFI_ERROR (Status) || (Part->Type != PARTITION_TYPE_GPT) ||
      !CompareGuid (&Part->Info.Gpt.PartitionTypeGUID, &gEfiPartTypeSystemPartGuid) ||
#if A05_VIRTUAL_OVERLAY
      (Part->Info.Gpt.StartingLBA != 2048) || (Part->Info.Gpt.EndingLBA != 534527)) {
#else
      (Part->Info.Gpt.StartingLBA != 2048) || (Part->Info.Gpt.EndingLBA != 1050623)) {
#endif
    return EFI_VOLUME_CORRUPTED;
  }
  Status = gBS->HandleProtocol (*Volume, &gEfiBlockIoProtocolGuid, (VOID **)&Block);
  if (EFI_ERROR (Status) || !Block->Media->LogicalPartition ||
#if A05_VIRTUAL_OVERLAY
      Block->Media->LastBlock != 532479) {
#else
      Block->Media->LastBlock != 1048575) {
#endif
    return EFI_UNSUPPORTED;
  }
#if A05_VIRTUAL_OVERLAY
  Print (L"A05 LAB GPT EFI System Partition 260 MiB\r\n");
#else
  Print (L"A05 LAB GPT EFI System Partition 512 MiB\r\n");
#endif
  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
CheckFiles (IN EFI_HANDLE Volume)
{
  STATIC CONST CHAR16 *Files[] = {
#if A05_VIRTUAL_OVERLAY
    L"\\EFI\\Microsoft\\Boot\\bootmgfw.efi", L"\\EFI\\Microsoft\\Boot\\BCD"
#else
    L"\\EFI\\BOOT\\BOOTAA64.EFI", L"\\EFI\\Microsoft\\Boot\\BCD",
    L"\\Boot\\boot.sdi", L"\\sources\\boot.wim"
#endif
  };
#if A05_VIRTUAL_OVERLAY
  STATIC CONST UINT64 Expected[] = {2647480, 16384};
#else
  STATIC CONST UINT64 Sizes[] = {3120648, 16384, 3170304, 330265241};
#endif
  EFI_FILE_PROTOCOL *Root;
  EFI_FILE_PROTOCOL *File;
  EFI_FILE_INFO     *Info;
  EFI_STATUS         Status;
  UINTN              Index;
  EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *Fs;
  Status = gBS->HandleProtocol (Volume, &gEfiSimpleFileSystemProtocolGuid, (VOID **)&Fs);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  Status = Fs->OpenVolume (Fs, &Root);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  Status = EFI_SUCCESS;
  for (Index = 0; Index < ARRAY_SIZE (Files); Index++) {
    Status = Root->Open (Root, &File, (CHAR16 *)Files[Index], EFI_FILE_MODE_READ, 0);
    if (EFI_ERROR (Status)) {
      break;
    }
    Info = FileHandleGetInfo (File);
    File->Close (File);
    if (Info == NULL) {
      Status = EFI_DEVICE_ERROR;
      break;
    }
    Print (L"A05 LAB %s %Lu\r\n", Files[Index], Info->FileSize);
#if A05_VIRTUAL_OVERLAY
    if (Info->FileSize != Expected[Index] && !(Index == 1 && Info->FileSize == 24576)) {
#else
    if (Info->FileSize != Sizes[Index]) {
#endif
      Status = EFI_BAD_BUFFER_SIZE;
    }
    FreePool (Info);
    if (EFI_ERROR (Status)) {
      break;
    }
  }
  Root->Close (Root);
  return Status;
}

EFI_STATUS
A05BootLabVolume (
  IN CONST A05_MEMORY_REPORT *Report
  )
{
  EFI_HANDLE Volume;
  EFI_STATUS Status;
  EFI_DEVICE_PATH_PROTOCOL *Path;
  EFI_LOADED_IMAGE_PROTOCOL *Loaded;
  EFI_EVENT Event;
  EFI_HANDLE Child = NULL;
  VOID *Table = NULL;
  if (Report->FreePages < EFI_SIZE_TO_PAGES (SIZE_1GB)) {
    return EFI_OUT_OF_RESOURCES;
  }
  Status = ConnectPioLab ();
  if (EFI_ERROR (Status)) {
    return Status;
  }
  Status = InstallBoardTables ();
  Print (L"A05 LAB install board tables %r\r\n", Status);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  Status = EfiEventGroupSignal (&gEfiEndOfDxeEventGroupGuid);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  Status = EfiGetSystemConfigurationTable (&gEfiAcpiTableGuid, &Table);
  Print (L"A05 LAB ACPI %r\r\n", Status);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  Status = ValidateAcpi (Table);
  if (EFI_ERROR (Status)) {
    Print (L"A05 LAB ACPI validation %r\r\n", Status);
    return Status;
  }
  Status = OpenLabDisk (&Volume);
  if (!EFI_ERROR (Status)) {
    Status = CheckFiles (Volume);
  }
  if (EFI_ERROR (Status)) {
    return Status;
  }
#if A05_VIRTUAL_OVERLAY
  Path = FileDevicePath (Volume, L"\\EFI\\Microsoft\\Boot\\bootmgfw.efi");
#else
  Path = FileDevicePath (Volume, L"\\EFI\\BOOT\\BOOTAA64.EFI");
#endif
  if (!Path) {
    return EFI_OUT_OF_RESOURCES;
  }
  Status = gBS->LoadImage (TRUE, gImageHandle, Path, NULL, 0, &Child);
  FreePool (Path);
  Print (L"A05 LAB LoadImage %r\r\n", Status);
  if (EFI_ERROR (Status)) {
    if (Child) {
      gBS->UnloadImage (Child);
    }
    return Status;
  }
  Status = gBS->HandleProtocol (Child, &gEfiLoadedImageProtocolGuid, (VOID **)&Loaded);
  if (EFI_ERROR (Status) || Loaded->DeviceHandle != Volume) {
    gBS->UnloadImage (Child);
    return EFI_LOAD_ERROR;
  }
  Status = gBS->CreateEvent (EVT_SIGNAL_EXIT_BOOT_SERVICES, TPL_NOTIFY, ExitLab, NULL, &Event);
  if (EFI_ERROR (Status)) {
    gBS->UnloadImage (Child);
    return Status;
  }
  Status = ValidateMemory ();
  Print (L"A05 LAB RAM guard %r\r\n", Status);
  if (EFI_ERROR (Status)) {
    gBS->CloseEvent (Event);
    gBS->UnloadImage (Child);
    return Status;
  }
  EfiSignalEventReadyToBoot ();
  Print (L"A05 LAB StartImage Windows Boot Manager ARM64\r\n");
  Status = gBS->StartImage (Child, NULL, NULL);
  gBS->CloseEvent (Event);
  return Status;
}
