#include "Memory.h"
#ifdef A05_CLOCK_STATUS
#include <Uefi.h>
#include <Library/PcdLib.h>
#endif
#include <A05RamBoot.h>
#include <A05Storage.h>
#include <Library/BaseLib.h>
#include <Library/A05EarlyMemoryLib.h>
#include <Library/A05PlatformMmioLib.h>
#include <Library/ArmMmuLib.h>
#include <Library/DebugLib.h>
#include <Library/HobLib.h>
#include <Library/MemoryAllocationLib.h>

extern EFI_GUID gA05DiagnosticFramebufferGuid;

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
  )
{
  EFI_PEI_HOB_POINTERS          Hob;
  ARM_MEMORY_REGION_DESCRIPTOR  *Map;
  UINTN                         Count;
  UINTN                         Index;
  UINTN                         Device;
  A05_PLATFORM_MMIO             Mmio;
  EFI_STATUS                    Status;
  A05_MEMORY_RANGE              Framebuffer;
  BOOLEAN                       HasFramebuffer;

  Status = A05ReadPlatformMmio (Fdt, &Mmio);
  if ((Status == EFI_NOT_FOUND) && UseQemuMmio) {
    Mmio.GicCount = 0;
    Mmio.UartPresent[0] = FALSE;
    Mmio.UartPresent[1] = FALSE;
  } else if (EFI_ERROR (Status)) {
    return Status;
  }

  if (UsePhoneUart && (!Mmio.UartPresent[0] || (Mmio.Uart[0].Base != 0x11002000))) {
    return EFI_UNSUPPORTED;
  }

  // LK can omit the framebuffer from /memory. Its explicit no-map node
  // still describes the allocation even when no RAM HOB covers the range.
  Framebuffer = *Display;
  HasFramebuffer = !UseQemuMmio && (Framebuffer.Size != 0) &&
                   ((Framebuffer.Base >= ImageBase + ImageSize) ||
                    (Framebuffer.Base + Framebuffer.Size <= ImageBase));
  Count = 0;
  for (Hob.Raw = GetHobList (); !END_OF_HOB_LIST (Hob); Hob.Raw = GET_NEXT_HOB (Hob)) {
    if ((GET_HOB_TYPE (Hob) == EFI_HOB_TYPE_RESOURCE_DESCRIPTOR) &&
        (Hob.ResourceDescriptor->ResourceType == EFI_RESOURCE_SYSTEM_MEMORY)) {
      Count++;
      if (HasFramebuffer &&
          (Framebuffer.Base < Hob.ResourceDescriptor->PhysicalStart + Hob.ResourceDescriptor->ResourceLength) &&
          (Hob.ResourceDescriptor->PhysicalStart < Framebuffer.Base + Framebuffer.Size)) {
        HasFramebuffer = FALSE;
      }
    }
  }

  // Reuse the system RAM HOBs so firmware reservations stay out of the map.
  // Image, FV, display, up to three virtual MMIO ranges, optional MSDC and clock pages,
  // optional pair of read-only guest sources and the terminating zero descriptor.
  Map = AllocateZeroPool ((Count + 7 + ((Devices & A05_MSDC0_PAGE) ? 1 : 0) + ((Devices & A05_QEMU_RAM_BOOT) ? 2 : 0) +
#ifdef A05_CLOCK_STATUS
                           (FeaturePcdGet (PcdA05EmmcClock) ? 1 : 0) +
#ifdef A05_MSDC_PLL
                           1 +
#endif
#endif
                           Mmio.GicCount + ARRAY_SIZE (Mmio.Uart)) * sizeof (*Map));
  if (Map == NULL) {
    return EFI_OUT_OF_RESOURCES;
  }

  Index = 0;
  for (Hob.Raw = GetHobList (); !END_OF_HOB_LIST (Hob); Hob.Raw = GET_NEXT_HOB (Hob)) {
    if ((GET_HOB_TYPE (Hob) == EFI_HOB_TYPE_RESOURCE_DESCRIPTOR) &&
        (Hob.ResourceDescriptor->ResourceType == EFI_RESOURCE_SYSTEM_MEMORY)) {
      Map[Index].PhysicalBase = Hob.ResourceDescriptor->PhysicalStart;
      Map[Index].VirtualBase  = Map[Index].PhysicalBase;
      Map[Index].Length       = Hob.ResourceDescriptor->ResourceLength;
      Map[Index].Attributes   = ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK;
      Index++;
    }
  }

  if (UseQemuMmio) {
    Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
      0x08000000, 0x08000000, 0x08000000, ARM_MEMORY_REGION_ATTRIBUTE_DEVICE
    };
  }
  if ((Devices & A05_QEMU_PL011) != 0) {
    Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
      0x09000000, 0x09000000, SIZE_4KB, ARM_MEMORY_REGION_ATTRIBUTE_DEVICE
    };
  }
  if ((Devices & A05_QEMU_FW_CFG) != 0) {
    Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
      0x09020000, 0x09020000, SIZE_4KB, ARM_MEMORY_REGION_ATTRIBUTE_DEVICE
    };
  }
  if ((Devices & A05_MSDC0_PAGE) != 0) {
    // SEC verified the full controller description. Map just the first page.
    Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
      A05_MSDC0_BASE, A05_MSDC0_BASE, SIZE_4KB, ARM_MEMORY_REGION_ATTRIBUTE_DEVICE
    };
  }
#ifdef A05_CLOCK_STATUS
  if (FeaturePcdGet (PcdA05EmmcClock)) {
    if ((Devices != A05_MSDC0_PAGE) || UseQemuMmio || UsePhoneUart) {
      return EFI_UNSUPPORTED;
    }
    Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
      A05_TOPCKGEN, A05_TOPCKGEN, A05_CLOCK_PAGES, ARM_MEMORY_REGION_ATTRIBUTE_DEVICE
    };
#ifdef A05_MSDC_PLL
    Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
      A05_APMIXED, A05_APMIXED, SIZE_4KB, ARM_MEMORY_REGION_ATTRIBUTE_DEVICE
    };
#endif
  }
#endif
  for (Device = 0; Device < Mmio.GicCount; Device++) {
    Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
      Mmio.Gic[Device].Base, Mmio.Gic[Device].Base, Mmio.Gic[Device].Size,
      ARM_MEMORY_REGION_ATTRIBUTE_DEVICE
    };
  }

  for (Device = 0; Device < ARRAY_SIZE (Mmio.Uart); Device++) {
    if ((UseQemuMmio || UsePhoneUart) && Mmio.UartPresent[Device]) {
      Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
        Mmio.Uart[Device].Base, Mmio.Uart[Device].Base, Mmio.Uart[Device].Size,
        ARM_MEMORY_REGION_ATTRIBUTE_DEVICE
      };
    }
  }

  // Reject DT apertures that would change the attributes of actual DRAM.
  for (Device = Count + (UseQemuMmio ? 1 : 0); Device < Index; Device++) {
    UINT64 Base = Map[Device].PhysicalBase;
    UINT64 End  = Base + Map[Device].Length;
    if (End > ImageBase && Base < ImageBase + ImageSize) {
      return EFI_COMPROMISED_DATA;
    }
    if (HasFramebuffer && (Base < Framebuffer.Base + Framebuffer.Size) && (End > Framebuffer.Base)) {
      HasFramebuffer = FALSE;
    }

    for (Hob.Raw = GetHobList (); !END_OF_HOB_LIST (Hob); Hob.Raw = GET_NEXT_HOB (Hob)) {
      if ((GET_HOB_TYPE (Hob) == EFI_HOB_TYPE_RESOURCE_DESCRIPTOR) &&
          (Base < Hob.ResourceDescriptor->PhysicalStart + Hob.ResourceDescriptor->ResourceLength) &&
          (Hob.ResourceDescriptor->PhysicalStart < End) &&
          ((Hob.ResourceDescriptor->ResourceType == EFI_RESOURCE_SYSTEM_MEMORY) ||
           (Hob.ResourceDescriptor->ResourceType == EFI_RESOURCE_MEMORY_RESERVED))) {
        return EFI_COMPROMISED_DATA;
      }
    }

    DEBUG ((DEBUG_INFO, "A05 SEC device mapping: 0x%Lx size 0x%Lx\n", Base, Map[Device].Length));
  }
  if ((Devices & A05_QEMU_RAM_BOOT) != 0) {
    // These ranges have already passed A05ValidateRamBoot. Leave them
    // reserved across EBS and allow the firmware to read the inputs only.
    Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
      A05_RAM_KERNEL_BASE, A05_RAM_KERNEL_BASE, ALIGN_VALUE (A05_RAM_KERNEL_SIZE, EFI_PAGE_SIZE),
      ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_RO
    };
    Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
      A05_LK_INITRD_BASE, A05_LK_INITRD_BASE, ALIGN_VALUE (A05_LK_INITRD_SIZE, EFI_PAGE_SIZE),
      ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_RO
    };
  }
  Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
    ImageBase, ImageBase, ImageSize, ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK
  };
  Map[Index++] = (ARM_MEMORY_REGION_DESCRIPTOR) {
    FvBase, FvBase, FvSize, ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_RO
  };
  if (HasFramebuffer) {
    Map[Index] = (ARM_MEMORY_REGION_DESCRIPTOR) {
      Framebuffer.Base, Framebuffer.Base, Framebuffer.Size,
      ARM_MEMORY_REGION_ATTRIBUTE_UNCACHED_UNBUFFERED
    };
    BuildGuidDataHob (&gA05DiagnosticFramebufferGuid, &Framebuffer, sizeof (Framebuffer));
  }

#ifdef A05_CLOCK_STATUS
  Status = ArmConfigureMmu (Map, NULL, NULL);
  if (!EFI_ERROR (Status) && FeaturePcdGet (PcdA05EmmcClock)) {
    // Preserve the device memory type. No stores to shared clock controls.
    Status = ArmSetMemoryAttributes (A05_TOPCKGEN, A05_CLOCK_PAGES, EFI_MEMORY_RO | EFI_MEMORY_XP,
                                     EFI_MEMORY_RO | EFI_MEMORY_XP);
#ifdef A05_MSDC_PLL
    if (!EFI_ERROR (Status)) {
      Status = ArmSetMemoryAttributes (A05_APMIXED, SIZE_4KB, EFI_MEMORY_RO | EFI_MEMORY_XP,
                                       EFI_MEMORY_RO | EFI_MEMORY_XP);
    }
#endif
  }
  return Status;
#else
  return ArmConfigureMmu (Map, NULL, NULL);
#endif
}
