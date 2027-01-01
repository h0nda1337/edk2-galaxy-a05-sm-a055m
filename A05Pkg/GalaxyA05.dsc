## @file
# Native SM-A055M diagnostic. References only this package and the locked EDK II tree.
##
[Defines]
  PLATFORM_NAME           = GalaxyA05
  PLATFORM_GUID           = 2ABDB302-2CD1-461E-A9EA-84EE5493A6F0
  PLATFORM_VERSION        = 0.1
  DSC_SPECIFICATION       = 0x0001001B
  DEFINE A05_SERVICES     = FALSE
  DEFINE A05_VIRTUAL_EL   = 0
  DEFINE A05_LAB_RAM      = FALSE
  DEFINE A05_LAB_SHELL    = FALSE
  DEFINE A05_LAB_LINUX    = FALSE
  DEFINE A05_LAB_RAMBOOT  = FALSE
  DEFINE A05_EMMC_READ    = FALSE
  DEFINE A05_EMMC_DMA     = FALSE
  DEFINE A05_EMMC_CLOCK   = FALSE
  DEFINE A05_EMMC_GPT     = FALSE
  DEFINE A05_EMMC_VERIFY  = FALSE
  DEFINE A05_EMMC_CRC     = FALSE
  DEFINE A05_EMMC_SYSTEM  = FALSE
  DEFINE A05_EMMC_OVERLAP = FALSE
  DEFINE A05_EMMC_OBSERVE = FALSE
  DEFINE A05_EMMC_PLL     = FALSE
  DEFINE A05_EMMC_REOPEN  = FALSE
  DEFINE A05_EMMC_TAIL    = FALSE
  DEFINE A05_EMMC_RESCAN  = FALSE
  DEFINE A05_EMMC_CROSSCHECK = FALSE
  DEFINE A05_EMMC_SCSI    = FALSE
!if $(A05_EMMC_CROSSCHECK) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcCrosscheck
!elseif $(A05_EMMC_SCSI) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcScsi
!elseif $(A05_EMMC_RESCAN) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcRescan
!elseif $(A05_EMMC_TAIL) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcTail
!elseif $(A05_EMMC_REOPEN) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcReopen
!elseif $(A05_EMMC_PLL) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcPll
!elseif $(A05_EMMC_OBSERVE) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcObserve
!elseif $(A05_EMMC_OVERLAP) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcOverlap
!elseif $(A05_EMMC_SYSTEM) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcSystem
!elseif $(A05_EMMC_CRC) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcCrc
!elseif $(A05_EMMC_VERIFY) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcVerify
!elseif $(A05_EMMC_GPT) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcGpt
!elseif $(A05_EMMC_CLOCK) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcClock
!elseif $(A05_EMMC_DMA) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-EmmcDma
!elseif $(A05_EMMC_READ) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-Emmc
!elseif $(A05_LAB_RAMBOOT) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-LabRamBoot
!elseif $(A05_LAB_LINUX) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-LabLinux
!elseif $(A05_LAB_SHELL) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-LabShell
!elseif $(A05_LAB_RAM) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-LabRam
!elseif $(A05_SERVICES) == TRUE
  OUTPUT_DIRECTORY        = Build/GalaxyA05-Services-$(A05_VIRTUAL_EL)
!else
  OUTPUT_DIRECTORY        = Build/GalaxyA05
!endif
  SUPPORTED_ARCHITECTURES = AARCH64
  BUILD_TARGETS           = DEBUG|RELEASE
  SKUID_IDENTIFIER        = DEFAULT
  FLASH_DEFINITION        = A05Pkg/GalaxyA05.fdf
  DEFINE CUSTOM_STACK_CHECK_LIB = DYNAMIC
  DEFINE A05_UART = FALSE

!include MdePkg/MdeLibs.dsc.inc

[BuildOptions]
  # SEC calls the PE/COFF helpers before its own fixups have run.
  GCC:*_*_AARCH64_CC_FLAGS = -fno-jump-tables -DDISABLE_NEW_DEPRECATED_INTERFACES
  GCC:RELEASE_*_AARCH64_CC_FLAGS = -DMDEPKG_NDEBUG

[BuildOptions.common.EDKII.DXE_CORE, BuildOptions.common.EDKII.DXE_DRIVER, BuildOptions.common.EDKII.UEFI_APPLICATION]
  GCC:*_GCC_AARCH64_DLINK_FLAGS = -z common-page-size=0x1000

[BuildOptions.common.EDKII.DXE_RUNTIME_DRIVER]
  GCC:*_GCC_AARCH64_DLINK_FLAGS = -z common-page-size=0x10000

[LibraryClasses]
  A05DiagnosticLib|A05Pkg/Library/A05DiagnosticLib/A05DiagnosticLib.inf
  A05EarlyMemoryLib|A05Pkg/Library/A05EarlyMemoryLib/A05EarlyMemoryLib.inf
  A05PlatformMmioLib|A05Pkg/Library/A05PlatformMmioLib/A05PlatformMmioLib.inf
  ArmLib|MdePkg/Library/ArmLib/ArmBaseLib.inf
  ArmMmuLib|UefiCpuPkg/Library/ArmMmuLib/ArmMmuBaseLib.inf
  ArmGenericTimerCounterLib|ArmPkg/Library/ArmGenericTimerVirtCounterLib/ArmGenericTimerVirtCounterLib.inf
  TimerLib|ArmPkg/Library/ArmArchTimerLib/ArmArchTimerLib.inf
  CacheMaintenanceLib|ArmPkg/Library/ArmCacheMaintenanceLib/ArmCacheMaintenanceLib.inf
  CpuExceptionHandlerLib|UefiCpuPkg/Library/CpuExceptionHandlerLib/DxeCpuExceptionHandlerLib.inf
  BaseLib|MdePkg/Library/BaseLib/BaseLib.inf
  BaseMemoryLib|MdePkg/Library/BaseMemoryLib/BaseMemoryLib.inf
  DebugLib|MdePkg/Library/BaseDebugLibNull/BaseDebugLibNull.inf
  DebugAgentLib|MdeModulePkg/Library/DebugAgentLibNull/DebugAgentLibNull.inf
  DevicePathLib|MdePkg/Library/UefiDevicePathLib/UefiDevicePathLib.inf
  DxeServicesLib|MdePkg/Library/DxeServicesLib/DxeServicesLib.inf
  DxeServicesTableLib|MdePkg/Library/DxeServicesTableLib/DxeServicesTableLib.inf
  FdtLib|MdePkg/Library/BaseFdtLib/BaseFdtLib.inf
  HobLib|MdePkg/Library/DxeHobLib/DxeHobLib.inf
  ImagePropertiesRecordLib|MdeModulePkg/Library/ImagePropertiesRecordLib/ImagePropertiesRecordLib.inf
  IoLib|MdePkg/Library/BaseIoLibIntrinsic/BaseIoLibIntrinsic.inf
  MemoryAllocationLib|MdePkg/Library/UefiMemoryAllocationLib/UefiMemoryAllocationLib.inf
  PcdLib|MdePkg/Library/DxePcdLib/DxePcdLib.inf
  PeCoffGetEntryPointLib|MdePkg/Library/BasePeCoffGetEntryPointLib/BasePeCoffGetEntryPointLib.inf
  PeCoffLib|MdePkg/Library/BasePeCoffLib/BasePeCoffLib.inf
  PeCoffExtraActionLib|MdePkg/Library/BasePeCoffExtraActionLibNull/BasePeCoffExtraActionLibNull.inf
  PerformanceLib|MdePkg/Library/BasePerformanceLibNull/BasePerformanceLibNull.inf
  PrintLib|MdePkg/Library/BasePrintLib/BasePrintLib.inf
  ReportStatusCodeLib|MdePkg/Library/BaseReportStatusCodeLibNull/BaseReportStatusCodeLibNull.inf
  SecurityManagementLib|MdeModulePkg/Library/DxeSecurityManagementLib/DxeSecurityManagementLib.inf
  UefiBootServicesTableLib|MdePkg/Library/UefiBootServicesTableLib/UefiBootServicesTableLib.inf
  UefiDecompressLib|MdePkg/Library/BaseUefiDecompressLib/BaseUefiDecompressLib.inf
  UefiLib|MdePkg/Library/UefiLib/UefiLib.inf
  UefiRuntimeServicesTableLib|MdePkg/Library/UefiRuntimeServicesTableLib/UefiRuntimeServicesTableLib.inf
  VariablePolicyHelperLib|MdeModulePkg/Library/VariablePolicyHelperLib/VariablePolicyHelperLib.inf
!if $(A05_UART) == TRUE
  SerialPortLib|A05Pkg/Library/A05SerialPortLib/A05SerialPortLib.inf
!else
  SerialPortLib|MdePkg/Library/BaseSerialPortLibNull/BaseSerialPortLibNull.inf
!endif

[LibraryClasses.common.SEC]
  PcdLib|MdePkg/Library/BasePcdLibNull/BasePcdLibNull.inf
  PrePiLib|EmbeddedPkg/Library/PrePiLib/PrePiLib.inf
  ExtractGuidedSectionLib|EmbeddedPkg/Library/PrePiExtractGuidedSectionLib/PrePiExtractGuidedSectionLib.inf
  HobLib|EmbeddedPkg/Library/PrePiHobLib/PrePiHobLib.inf
  PrePiHobListPointerLib|ArmPlatformPkg/Library/PrePiHobListPointerLib/PrePiHobListPointerLib.inf
  MemoryAllocationLib|EmbeddedPkg/Library/PrePiMemoryAllocationLib/PrePiMemoryAllocationLib.inf
  NULL|MdeModulePkg/Library/LzmaCustomDecompressLib/LzmaCustomDecompressLib.inf

[LibraryClasses.common.DXE_CORE]
  HobLib|MdePkg/Library/DxeCoreHobLib/DxeCoreHobLib.inf
  MemoryAllocationLib|MdeModulePkg/Library/DxeCoreMemoryAllocationLib/DxeCoreMemoryAllocationLib.inf
  ExtractGuidedSectionLib|MdePkg/Library/DxeExtractGuidedSectionLib/DxeExtractGuidedSectionLib.inf
  NULL|MdeModulePkg/Library/DxeCrc32GuidedSectionExtractLib/DxeCrc32GuidedSectionExtractLib.inf

[PcdsFeatureFlag]
  gA05TokenSpaceGuid.PcdA05UartEnabled|$(A05_UART)
  gA05TokenSpaceGuid.PcdA05BootServices|$(A05_SERVICES)
  gA05TokenSpaceGuid.PcdA05LabRam|$(A05_LAB_RAM)
  gA05TokenSpaceGuid.PcdA05LabShell|$(A05_LAB_SHELL)
  gA05TokenSpaceGuid.PcdA05LabLinux|$(A05_LAB_LINUX)
  gA05TokenSpaceGuid.PcdA05LabRamBoot|$(A05_LAB_RAMBOOT)
  gA05TokenSpaceGuid.PcdA05EmmcRead|$(A05_EMMC_READ)
  gA05TokenSpaceGuid.PcdA05EmmcDma|$(A05_EMMC_DMA)
  gA05TokenSpaceGuid.PcdA05EmmcClock|$(A05_EMMC_CLOCK)

[PcdsFixedAtBuild]
  gA05TokenSpaceGuid.PcdA05VirtualEl|$(A05_VIRTUAL_EL)
  gArmPlatformTokenSpaceGuid.PcdCPUCorePrimaryStackSize|0x10000
  gArmPlatformTokenSpaceGuid.PcdSystemMemoryUefiRegionSize|0x04000000
  gEfiMdeModulePkgTokenSpaceGuid.PcdFirmwareVendor|L"A05 EDK II"
  gEfiMdeModulePkgTokenSpaceGuid.PcdFirmwareRevision|0x00000001
  gEfiMdeModulePkgTokenSpaceGuid.PcdFirmwareVersionString|L"SM-A055M laboratory"
  gEfiMdeModulePkgTokenSpaceGuid.PcdImageProtectionPolicy|0x3
  gEfiMdeModulePkgTokenSpaceGuid.PcdDxeNxMemoryProtectionPolicy|0xC000000000007FD5
  gEfiMdeModulePkgTokenSpaceGuid.PcdCpuStackGuard|TRUE

[Components]
!if $(A05_EMMC_CROSSCHECK) == TRUE
  A05Pkg/Sec/A05Sec.inf {
    <BuildOptions>
      GCC:*_*_AARCH64_CC_FLAGS = -DA05_CLOCK_STATUS -DA05_MSDC_PLL -DA05_MSDC_REOPEN -DA05_QEMU_CROSSCHECK
  }
!elseif $(A05_EMMC_SCSI) == TRUE
  A05Pkg/Sec/A05Sec.inf {
    <BuildOptions>
      GCC:*_*_AARCH64_CC_FLAGS = -DA05_CLOCK_STATUS -DA05_MSDC_PLL -DA05_MSDC_REOPEN -DA05_QEMU_SCSI
  }
!elseif $(A05_EMMC_REOPEN) == TRUE || $(A05_EMMC_TAIL) == TRUE || $(A05_EMMC_RESCAN) == TRUE
  A05Pkg/Sec/A05Sec.inf {
    <BuildOptions>
      GCC:*_*_AARCH64_CC_FLAGS = -DA05_CLOCK_STATUS -DA05_MSDC_PLL -DA05_MSDC_REOPEN
  }
!elseif $(A05_EMMC_PLL) == TRUE
  A05Pkg/Sec/A05Sec.inf {
    <BuildOptions>
      GCC:*_*_AARCH64_CC_FLAGS = -DA05_CLOCK_STATUS -DA05_MSDC_PLL
  }
!elseif $(A05_EMMC_CLOCK) == TRUE
  A05Pkg/Sec/A05Sec.inf {
    <BuildOptions>
      GCC:*_*_AARCH64_CC_FLAGS = -DA05_CLOCK_STATUS
  }
!else
  A05Pkg/Sec/A05Sec.inf
!endif
  MdeModulePkg/Core/Dxe/DxeMain.inf
  MdeModulePkg/Universal/PCD/Dxe/Pcd.inf {
    <LibraryClasses>
      PcdLib|MdePkg/Library/BasePcdLibNull/BasePcdLibNull.inf
  }
  MdeModulePkg/Universal/DevicePathDxe/DevicePathDxe.inf {
    <LibraryClasses>
      PcdLib|MdePkg/Library/BasePcdLibNull/BasePcdLibNull.inf
  }
  ArmPkg/Drivers/CpuDxe/CpuDxe.inf
  MdeModulePkg/Universal/SecurityStubDxe/SecurityStubDxe.inf
!if $(A05_EMMC_CROSSCHECK) == TRUE
  A05Pkg/Drivers/A05Dxe/A05CrosscheckDxe.inf
!elseif $(A05_EMMC_SCSI) == TRUE
  A05Pkg/Drivers/A05Dxe/A05ScsiProbeDxe.inf
!elseif $(A05_EMMC_RESCAN) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcRescanDxe.inf
!elseif $(A05_EMMC_TAIL) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcTailDxe.inf
!elseif $(A05_EMMC_REOPEN) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcReopenDxe.inf
!elseif $(A05_EMMC_PLL) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcPllDxe.inf
!elseif $(A05_EMMC_OBSERVE) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcObserveDxe.inf
!elseif $(A05_EMMC_OVERLAP) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcOverlapDxe.inf
!elseif $(A05_EMMC_SYSTEM) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcSystemDxe.inf
!elseif $(A05_EMMC_CRC) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcCrcDxe.inf
!elseif $(A05_EMMC_VERIFY) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcVerifyDxe.inf
!elseif $(A05_EMMC_GPT) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcGptDxe.inf
!elseif $(A05_EMMC_CLOCK) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcClockDxe.inf
!elseif $(A05_EMMC_DMA) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcDmaDxe.inf
!elseif $(A05_EMMC_READ) == TRUE
  A05Pkg/Drivers/A05Dxe/A05EmmcDxe.inf
!else
  A05Pkg/Drivers/A05Dxe/A05Dxe.inf
!endif

!if $(A05_SERVICES) == TRUE
!include A05Pkg/Services.dsc.inc
!endif

!if $(A05_LAB_SHELL) == TRUE
!include A05Pkg/LabShell.dsc.inc
!endif
