// SM-A055M single-core SEC. The DTB supplied by LK is read only and is
// consumed before the new translation tables take effect.
#include <PiPei.h>
#include <A05MemoryReport.h>
#include <A05Display.h>
#include <Pi/PiBootMode.h>
#include <AArch64/AArch64.h>
#include <Library/ArmLib.h>
#include <Library/A05DiagnosticLib.h>
#include <Library/A05PlatformMmioLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/CacheMaintenanceLib.h>
#include <Library/FdtLib.h>
#include <Library/HobLib.h>
#include <Library/PcdLib.h>
#include <Library/PeCoffLib.h>
#include <Library/PrePiHobListPointerLib.h>
#include <Library/PrePiLib.h>
#include <Library/SerialPortLib.h>
#include "Memory.h"
#include "Services.h"
#include "LabLinux.h"

// EDK II AutoGen provides the SEC constructor list with no arguments.
VOID EFIAPI ProcessLibraryConstructorList (VOID);

#define FD_SIZE      FixedPcdGet32 (PcdFdSize)
#define FV_SIZE      FixedPcdGet32 (PcdFvSize)
#define POOL_SIZE    FixedPcdGet32 (PcdSystemMemoryUefiRegionSize)
#define STACK_SIZE   FixedPcdGet32 (PcdCPUCorePrimaryStackSize)

// One contiguous bank reported by LK, below 4 GiB and above the first
// firmware, DTB, initrd and crash log allocations. The live FDT must agree.
#define LOW_START    0x4E000000ULL
#define LOW_END      0x6E000000ULL

EFI_STATUS
EFIAPI
A05BuildMemoryHobs (
  IN CONST VOID         *Fdt,
  IN UINT64             ImageBase,
  IN UINT32             ImageSize,
  OUT A05_MEMORY_RANGE  *Display
  );

STATIC_ASSERT (FD_SIZE - FV_SIZE == SIZE_512KB, "Inconsistent Linux Image entry");
STATIC_ASSERT (STACK_SIZE < POOL_SIZE, "SEC stack does not fit the pool");
typedef struct {
  A05_MEMORY_RANGE      Display;
  A05_MEMORY_INVENTORY  Inventory;
#ifdef A05_MSDC_REOPEN
  // The shell and this diagnostic are mutually exclusive.
  union {
    A05_MEMORY_RANGE  Spare;
    A05_DISPLAY_MODE  Mode;
  };
#else
  A05_DISPLAY_MODE      Mode;
#endif
} A05_HANDOFF;

STATIC_ASSERT (sizeof (A05_HANDOFF) == 64, "Entry.S reserves one handoff");
STATIC_ASSERT (LOW_END <= A05_LK_FB_BASE, "Pool and display windows overlap");

RETURN_STATUS
EFIAPI
A05RelocateSec (
  IN EFI_PEI_FV_HANDLE         Volume,
  IN PE_COFF_LOADER_READ_FILE  ReadImage
  )
{
  PE_COFF_LOADER_IMAGE_CONTEXT  Context;
  EFI_PEI_FILE_HANDLE           File;
  VOID                          *Te;
  RETURN_STATUS                 Status;

  // The only SEC file in A05SEC is a relocatable TE section. The read
  // callback is passed as a PC-relative address before fixups are available.
  File = NULL;
  Status = FfsFindNextFile (EFI_FV_FILETYPE_SECURITY_CORE, Volume, &File);
  if (RETURN_ERROR (Status)) {
    return Status;
  }

  Status = FfsFindSectionData (EFI_SECTION_TE, File, &Te);
  if (RETURN_ERROR (Status)) {
    return Status;
  }

  ZeroMem (&Context, sizeof (Context));
  Context.Handle    = Te;
  Context.ImageRead = ReadImage;
  Status = PeCoffLoaderGetImageInfo (&Context);
  if (RETURN_ERROR (Status)) {
    return Status;
  }

  if (!Context.IsTeImage || (Context.Machine != IMAGE_FILE_MACHINE_ARM64)) {
    return RETURN_UNSUPPORTED;
  }

  if (Context.ImageAddress != (UINTN)Te) {
    Context.ImageAddress = (UINTN)Te;
    return PeCoffLoaderRelocateImage (&Context);
  }

  return RETURN_SUCCESS;
}

STATIC
BOOLEAN
CheckUart (
  IN CONST VOID               *Fdt,
  IN CONST A05_PLATFORM_MMIO  *Mmio
  )
{
  INT32         Uart;
  INT32         Size;
  CONST UINT32  *Reg;

  if (!Mmio->UartPresent[0] || (FdtAddressCells (Fdt, 0) != 2) || (FdtSizeCells (Fdt, 0) != 2)) {
    return FALSE;
  }

  // Page rounding must not hide a shifted or partial serial port.
  Uart = FdtPathOffset (Fdt, "/serial@11002000");
  if (Uart < 0) {
    return FALSE;
  }

  Reg = FdtGetProp (Fdt, Uart, "reg", &Size);
  return (Reg != NULL) && (Size == 4 * sizeof (UINT32)) && ((Reg[0] | Reg[2]) == 0) &&
         (Fdt32ToCpu (Reg[1]) == 0x11002000) && (Fdt32ToCpu (Reg[3]) == SIZE_4KB);
}

#ifdef A05_MSDC_REOPEN
// Search only within the approved low window, below the selected DXE pool.
// This is a size calculation on the live FDT. Do not map, allocate or probe
// the reported range. Check the exclusions again for every candidate.
STATIC
VOID
MeasureSpare (
  IN OUT A05_MEMORY_RANGE         *Clipped,
  IN UINTN                        Count,
  IN CONST A05_MEMORY_LAYOUT      *Layout,
  IN UINT64                       Ceiling,
  OUT A05_MEMORY_RANGE            *Spare
  )
{
  A05_MEMORY_RANGE  Candidate;
  UINTN             Index;
  UINTN             Used;
  UINTN             Low;
  UINTN             High;
  UINTN             Mid;

  ZeroMem (Spare, sizeof (*Spare));
  Used = 0;
  for (Index = 0; Index < Count; Index++) {
    if (Clipped[Index].Base < Ceiling) {
      Candidate = Clipped[Index];
      Candidate.Size = MIN (Candidate.Size, Ceiling - Candidate.Base);
      Clipped[Used++] = Candidate;
    }
  }
  Low  = 0;
  High = (UINTN)((Ceiling - LOW_START) / SIZE_1MB);
  while (Low < High) {
    Mid = Low + (High - Low + 1) / 2;
    if (RETURN_ERROR (A05SelectEarlyMemory (
                        Clipped, Used, Layout->Excluded, Layout->ExcludedCount,
                        Mid * SIZE_1MB, &Candidate))) {
      High = Mid - 1;
    } else {
      *Spare = Candidate;
      Low = Mid;
    }
  }
}
#endif

UINT64
EFIAPI
A05SelectPool (
  IN CONST VOID         *Fdt,
  IN UINT64             Fd,
  OUT A05_HANDOFF       *Handoff
  )
{
  CONST A05_MEMORY_RANGE  Image = { Fd, FD_SIZE };
  A05_PLATFORM_MMIO       Mmio;
  A05_MEMORY_LAYOUT       Layout;
  A05_MEMORY_RANGE        Clipped[A05_MAX_RAM_BANKS];
  A05_MEMORY_RANGE        Pool;
  RETURN_STATUS           Status;
  UINTN                   Index;
  UINT64                  Low;
  UINT64                  High;
  UINTN                   Count;
  UINTN                   Other;
  INT32                   Length;
  CONST CHAR8             *Compatible;

  Status = A05ReadMemoryLayout (Fdt, &Image, &Layout);
  if (RETURN_ERROR (Status)) {
    return 0;
  }

#ifdef A05_QEMU_CROSSCHECK
  // Synthetic-only marker. Stop before selecting a stack or mapping MSDC.
  if ((FdtGetProp (Fdt, 0, "a05,qemu-crosscheck-test", &Length) == NULL) || (Length != 0)) {
    return 0;
  }
#elif defined (A05_QEMU_SCSI)
  // This profile is confined to an explicitly marked QEMU test fixture.
  // Reject the ordinary LK tree before building the device memory map.
  if ((FdtGetProp (Fdt, 0, "a05,qemu-scsi-test", &Length) == NULL) || (Length != 0)) {
    return 0;
  }
#endif
  Compatible = FdtGetProp (Fdt, 0, "compatible", &Length);
  if ((Compatible == NULL) || (Length <= 0) ||
      (FdtStringListContains (Compatible, Length, "mediatek,MT6768") != 1)) {
    return 0;
  }

  // Reject conflicting MMIO before selecting a stack, even if that
  // particular address won't be used by a driver in this image.
  if (RETURN_ERROR (A05ReadPlatformMmio (Fdt, &Mmio))) {
    return 0;
  }

  if (FeaturePcdGet (PcdA05UartEnabled) && !CheckUart (Fdt, &Mmio)) {
    return 0;
  }

  if (FeaturePcdGet (PcdA05BootServices) && !A05CheckServices (Fdt, &Mmio)) {
    return 0;
  }

#ifdef A05_CLOCK_STATUS
  if (!FeaturePcdGet (PcdA05EmmcClock) || !FeaturePcdGet (PcdA05EmmcDma)) {
    return 0;
  }
#else
  STATIC_ASSERT (!FixedPcdGetBool (PcdA05EmmcClock), "Missing clock mapping support");
#endif

  if (FeaturePcdGet (PcdA05EmmcDma) && !FeaturePcdGet (PcdA05EmmcRead)) {
    return 0;
  }

  if (FeaturePcdGet (PcdA05EmmcRead) &&
      (FeaturePcdGet (PcdA05BootServices) || FeaturePcdGet (PcdA05UartEnabled) ||
       FeaturePcdGet (PcdA05LabRam) || FeaturePcdGet (PcdA05LabShell) ||
       !A05CheckStorage (Fdt, &Mmio, &Layout))) {
    return 0;
  }

  if (FeaturePcdGet (PcdA05LabRamBoot) && !FeaturePcdGet (PcdA05LabLinux)) {
    return 0;
  }

  if (FeaturePcdGet (PcdA05LabLinux) &&
      (!FeaturePcdGet (PcdA05LabRam) || !FeaturePcdGet (PcdA05LabShell))) {
    return 0;
  }

  if (FeaturePcdGet (PcdA05LabRam)) {
    // This build must never use an ordinary LK handoff. The QEMU test
    // reserves the synthetic loader and the emulator's own copy of the DTB.
    INT32         Fixture;
    CONST UINT32  *Reg;
    BOOLEAN       DtbReserved;
    BOOLEAN       LoaderReserved;

    Fixture = FdtPathOffset (Fdt, "/reserved-memory/a05-qemu-harness");
    if ((Fixture < 0) || !FeaturePcdGet (PcdA05BootServices) ||
        FeaturePcdGet (PcdA05UartEnabled) || (FixedPcdGet8 (PcdA05VirtualEl) != 0) ||
        (FdtGetProp (Fdt, Fixture, "a05,expanded-ram-test", &Length) == NULL) || (Length != 0)) {
      return 0;
    }

    Reg = FdtGetProp (Fdt, Fixture, "reg", &Length);
    if ((Reg == NULL) || (Length != 8 * sizeof (UINT32)) ||
        ((Reg[0] | Reg[2] | Reg[4] | Reg[6]) != 0) ||
        (Fdt32ToCpu (Reg[1]) != 0x40000000) || (Fdt32ToCpu (Reg[3]) != SIZE_512KB) ||
        (Fdt32ToCpu (Reg[5]) != 0x407FF000) || (Fdt32ToCpu (Reg[7]) != SIZE_8KB)) {
      return 0;
    }

    DtbReserved    = FALSE;
    LoaderReserved = FALSE;
    for (Index = 0; Index < Layout.ExcludedCount; Index++) {
      DtbReserved    |= (Layout.Excluded[Index].Base == 0x40000000) &&
                        (Layout.Excluded[Index].Size == SIZE_512KB);
      LoaderReserved |= (Layout.Excluded[Index].Base == 0x407FF000) &&
                        (Layout.Excluded[Index].Size == SIZE_8KB);
    }

    if (!DtbReserved || !LoaderReserved) {
      return 0;
    }

    if (FeaturePcdGet (PcdA05LabLinux) &&
        ((FdtGetProp (Fdt, Fixture, "a05,linux-test", &Length) == NULL) || (Length != 0) ||
         !A05ValidateVirtualDtb (Fd, Fdt, &Layout))) {
      return 0;
    }
  }

  for (Index = 0; Index < Mmio.GicCount; Index++) {
    if (Mmio.Gic[Index].Base + Mmio.Gic[Index].Size > 0x40000000ULL) {
      return 0;
    }
  }

  for (Index = 0; Index < ARRAY_SIZE (Mmio.Uart); Index++) {
    if (Mmio.UartPresent[Index] &&
        (Mmio.Uart[Index].Base + Mmio.Uart[Index].Size > 0x40000000ULL)) {
      return 0;
    }
  }

  // Check every range before clipping. An overlapping pair must not be
  // hidden by the reduced memory map exposed to the diagnostic.
  Count = 0;
  ZeroMem (Handoff, sizeof (*Handoff));
  Handoff->Inventory.Banks = Layout.BankCount;
  for (Index = 0; Index < Layout.BankCount; Index++) {
    Low = Layout.Banks[Index].Base;
    if ((Low > MAX_UINT64 - Layout.Banks[Index].Size) ||
        (((Low | Layout.Banks[Index].Size) & EFI_PAGE_MASK) != 0)) {
      return 0;
    }

    if (Handoff->Inventory.DeclaredBytes > MAX_UINT64 - Layout.Banks[Index].Size) {
      return 0;
    }

    Handoff->Inventory.DeclaredBytes += Layout.Banks[Index].Size;
    High = Low + Layout.Banks[Index].Size;
    if (FeaturePcdGet (PcdA05LabRam) && ((Low < 0x40000000ULL) || (High > 0x140000000ULL))) {
      return 0;
    }

    for (Other = Index + 1; Other < Layout.BankCount; Other++) {
      if ((Layout.Banks[Other].Base < High) &&
          ((Layout.Banks[Other].Base >= Low) ||
           (Layout.Banks[Other].Size > Low - Layout.Banks[Other].Base))) {
        return 0;
      }
    }

    High = MIN (LOW_END, High);
    Low  = MAX (LOW_START, Low);
    if (High > Low) {
      Clipped[Count++] = (A05_MEMORY_RANGE){ Low, High - Low };
    }
  }

  Status = A05SelectEarlyMemory (Clipped, Count, Layout.Excluded, Layout.ExcludedCount,
                                 POOL_SIZE, &Pool);
  if (RETURN_ERROR (Status)) {
    return 0;
  }

  Handoff->Inventory.PoolBase = Pool.Base;
  Handoff->Inventory.PoolSize = Pool.Size;
#ifdef A05_MSDC_REOPEN
  if (FeaturePcdGet (PcdA05LabShell) || !FeaturePcdGet (PcdA05EmmcRead)) {
    return 0;
  }
  MeasureSpare (Clipped, Count, &Layout, Pool.Base, &Handoff->Spare);
#endif
  if (A05ReadFramebuffer (Fdt, &Layout, &Handoff->Display)) {
    if (FeaturePcdGet (PcdA05LabShell) &&
        (!FeaturePcdGet (PcdA05LabRam) || !A05CheckMode (Fdt, &Handoff->Mode))) {
      return 0;
    }

    A05PaintStage (&Handoff->Display, A05StageSec);
  } else if (FeaturePcdGet (PcdA05LabShell) || FeaturePcdGet (PcdA05EmmcRead)) {
    return 0;
  }

  __asm__ __volatile__ ("movz xzr, #0xa053\n\tmovk xzr, #0x5ec1, lsl #16" ::: "memory");
  return Pool.Base;
}

VOID
EFIAPI
A05SecMain (
  IN CONST VOID              *Fdt,
  IN UINT64                  Fd,
  IN UINT64                  Pool,
  IN A05_HANDOFF             *Handoff
  )
{
  CONST UINT64                Volume = Fd + FD_SIZE - FV_SIZE;
  CONST UINT64                Stack = Pool + POOL_SIZE - STACK_SIZE;
  EFI_HOB_HANDOFF_INFO_TABLE  *Hobs;
  EFI_STATUS                  Status;
  STATIC UINT8                Message[] = "A05 EDK II SEC reached\r\n";

  if (ArmReadCurrentEL () == AARCH64_EL2) {
    ArmWriteHcr (ArmReadHcr () | ARM_HCR_TGE);
  }

  ArmInvalidateInstructionCache ();
  ArmEnableInstructionCache ();
  InvalidateDataCacheRange ((VOID *)(UINTN)Fd, FD_SIZE);
  Hobs = HobConstructor ((VOID *)(UINTN)Pool, POOL_SIZE, (VOID *)(UINTN)Pool, (VOID *)(UINTN)Stack);
  if (Hobs == NULL) {
    return;
  }

  PrePeiSetHobList (Hobs);
  ProcessLibraryConstructorList ();
#ifdef A05_MSDC_REOPEN
  if ((BuildGuidDataHob (&gA05ReopenRangeGuid, &Handoff->Spare, sizeof (Handoff->Spare)) == NULL) ||
      (BuildGuidDataHob (&gA05MemoryInventoryGuid, &Handoff->Inventory, sizeof (Handoff->Inventory)) == NULL)) {
    return;
  }
#else
  if (FeaturePcdGet (PcdA05BootServices) &&
      (BuildGuidDataHob (&gA05MemoryInventoryGuid, &Handoff->Inventory, sizeof (Handoff->Inventory)) == NULL)) {
    return;
  }
#endif

  if (FeaturePcdGet (PcdA05LabShell) &&
      (BuildGuidDataHob (&gA05GopModeGuid, &Handoff->Mode, sizeof (Handoff->Mode)) == NULL)) {
    return;
  }

  if (FeaturePcdGet (PcdA05LabRam)) {
    A05_MEMORY_RANGE  LabDisplay;

    Status = A05BuildMemoryHobs (Fdt, Fd, FD_SIZE, &LabDisplay);
    if (EFI_ERROR (Status) || (CompareMem (&LabDisplay, &Handoff->Display, sizeof (LabDisplay)) != 0)) {
      return;
    }
  } else {
    // The physical profile only publishes the explicitly selected pool.
    BuildResourceDescriptorHob (
      EFI_RESOURCE_SYSTEM_MEMORY,
      EFI_RESOURCE_ATTRIBUTE_PRESENT | EFI_RESOURCE_ATTRIBUTE_INITIALIZED |
      EFI_RESOURCE_ATTRIBUTE_WRITE_BACK_CACHEABLE | EFI_RESOURCE_ATTRIBUTE_TESTED,
      Pool, POOL_SIZE
      );
  }
  if (FeaturePcdGet (PcdA05LabLinux) && !A05PublishVirtualDtb ()) {
    return;
  }

  Status = A05ConfigureMmu (Fdt, Fd, FD_SIZE, Volume, FV_SIZE, FALSE,
                            FeaturePcdGet (PcdA05UartEnabled),
                            (FeaturePcdGet (PcdA05EmmcRead) ? A05_MSDC0_PAGE : 0) |
                            (FeaturePcdGet (PcdA05LabShell) ? A05_QEMU_PL011 : 0) |
                            (FeaturePcdGet (PcdA05LabRamBoot) ? A05_QEMU_RAM_BOOT :
                             (FeaturePcdGet (PcdA05LabLinux) ? A05_QEMU_FW_CFG : 0)),
                            &Handoff->Display);
  if (EFI_ERROR (Status)) {
    return;
  }

  A05PaintStageFromHob (A05StageMmu);
  __asm__ __volatile__ ("movz xzr, #0xa054\n\tmovk xzr, #0x5ec2, lsl #16" ::: "memory");
  if (FeaturePcdGet (PcdA05UartEnabled)) {
    SerialPortInitialize ();
    SerialPortWrite (Message, sizeof (Message) - 1);
  }

  BuildStackHob (Stack, STACK_SIZE);
  BuildCpuHob (ArmGetPhysicalAddressBits (), FixedPcdGet8 (PcdPrePiCpuIoSize));
  SetBootMode (BOOT_WITH_FULL_CONFIGURATION);
  BuildFvHob (Volume, FV_SIZE);
  if (!EFI_ERROR (DecompressFirstFv ())) {
    LoadDxeCoreFromFv (NULL, SIZE_128KB);
  }
}
