// A terminal OS-loader exercise for the virtual A05 only. No OS or storage.
#include <Uefi.h>
#include <A05MemoryReport.h>
#include <Library/A05EarlyMemoryLib.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/PcdLib.h>
#include <Protocol/GraphicsOutput.h>
#include <Protocol/LoadedImage.h>
#include <Protocol/ShellParameters.h>
#include "RamTest.h"
#include "RamWrite.h"
#include "StrobeTest.h"

#define MAP_CAPACITY  SIZE_64KB
#define BLOCK_PAGES   (1 + EFI_SIZE_TO_PAGES (MAP_CAPACITY))

typedef struct {
  UINT64           Signature;
  UINT64           SystemTable;
  UINT64           ImageBase;
  UINT64           ImageSize;
  UINT64           FrameBuffer;
  UINT64           Pitch;
  UINT64           MapBytes;
  UINT64           Key;
  UINT64           DescriptorBytes;
  UINT64           Version;
  UINT64           Attempts;
  volatile UINT64  Notifications;
  UINT64           ExtraPage;
  UINT64           FirstKey;
  UINT64           Year;
  UINT64           Status;
} HANDOFF;

STATIC_ASSERT (
  sizeof (HANDOFF) + sizeof (A05_MEMORY_REPORT) + sizeof (A05_RAM_TEST) <= EFI_PAGE_SIZE,
  "Snapshots and handshake must fit"
  );
STATIC_ASSERT (sizeof (HANDOFF) == 128, "Check the monitor layout before changing this record");

STATIC
VOID
EFIAPI
OnExit (
  IN EFI_EVENT  Event,
  IN VOID       *Context
  )
{
  HANDOFF  *Report;

  (VOID)Event;
  Report = Context;
  Report->Notifications++;
  __asm__ __volatile__ ("movz xzr, #0xa067\n\tmovk xzr, #0xc017, lsl #16" ::: "memory");
}

STATIC
EFI_STATUS
FindDisplay (
  IN  EFI_BOOT_SERVICES  *Boot,
  OUT HANDOFF            *Report
  )
{
  EFI_GRAPHICS_OUTPUT_PROTOCOL          *Gop;
  EFI_GRAPHICS_OUTPUT_MODE_INFORMATION  *Info;
  EFI_HANDLE                            *Devices;
  UINTN                                 Count;
  UINTN                                 Index;
  EFI_STATUS                            Status;

  Status = Boot->LocateHandleBuffer (ByProtocol, &gEfiGraphicsOutputProtocolGuid, NULL, &Count, &Devices);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  for (Index = 0; Index < Count; Index++) {
    Status = Boot->HandleProtocol (Devices[Index], &gEfiGraphicsOutputProtocolGuid, (VOID **)&Gop);
    if (EFI_ERROR (Status) || (Gop->Mode == NULL) || (Gop->Mode->FrameBufferBase != A05_LK_FB_BASE)) {
      continue;
    }

    Info = Gop->Mode->Info;
    if ((Info != NULL) && (Info->HorizontalResolution == 720) && (Info->VerticalResolution == 1600) &&
        (Info->PixelFormat == PixelBlueGreenRedReserved8BitPerColor) &&
        (Info->PixelsPerScanLine >= 720) && (Info->PixelsPerScanLine <= A05_LK_FB_SIZE / (1600 * 4)) &&
        (Gop->Mode->FrameBufferSize == Info->PixelsPerScanLine * 1600 * 4)) {
      Report->FrameBuffer = Gop->Mode->FrameBufferBase;
      Report->Pitch = Info->PixelsPerScanLine * 4;
      break;
    }
  }

  Boot->FreePool (Devices);
  return (Index == Count) ? EFI_NOT_FOUND : EFI_SUCCESS;
}

// A failed ExitBootServices may already have quiesced the firmware. Never
// return through the Shell, use protocol functions or log through ConOut here.
STATIC
VOID
Finish (
  IN HANDOFF     *Report,
  IN EFI_STATUS  Status
  )
{
  volatile UINT32  *Row;
  UINTN            X;
  UINTN            Y;

  Report->Status = Status;
  if (Status == EFI_SUCCESS) {
    // Paint using only the physical address and row pitch copied before exit.
    for (Y = 96; Y < 112; Y++) {
      Row = (volatile UINT32 *)(UINTN)(Report->FrameBuffer + Y * Report->Pitch);
      for (X = 48; X < 672; X++) {
        Row[X] = (Report->Attempts == 1) ? 0x0036D79F : 0x0063B8FF;
      }
    }

    __asm__ __volatile__ (
      "dsb sy\n\tmov x19, %0\n\t"
      "movz xzr, #0xa069\n\tmovk xzr, #0xc019, lsl #16\n\t"
      "1: wfe\n\tb 1b" :: "r" (Report) : "x19", "memory");
  }

  __asm__ __volatile__ (
    "dsb sy\n\tmov x19, %0\n\t"
    "movz xzr, #0xa06a\n\tmovk xzr, #0xc01a, lsl #16\n\t"
    "1: wfe\n\tb 1b" :: "r" (Report) : "x19", "memory");
  for (;;) {
    CpuDeadLoop ();
  }
}

EFI_STATUS
EFIAPI
UefiMain (
  IN EFI_HANDLE        ImageHandle,
  IN EFI_SYSTEM_TABLE  *SystemTable
  )
{
  EFI_BOOT_SERVICES              *Boot;
  EFI_LOADED_IMAGE_PROTOCOL      *Loaded;
  EFI_SHELL_PARAMETERS_PROTOCOL  *Args;
  EFI_PHYSICAL_ADDRESS           Block;
  EFI_EVENT                      Event;
  EFI_MEMORY_DESCRIPTOR          *Map;
  UINT32                         Version;
  HANDOFF                        *Report;
  A05_MEMORY_REPORT              *Snapshot;
  EFI_STATUS                     Status;
  EFI_TIME                       Now;
  BOOLEAN                        Retry;
  BOOLEAN                        TestRam;
  EFI_RESET_TYPE                 ResetType;

  if (!FeaturePcdGet (PcdA05LabShell)) {
    return EFI_UNSUPPORTED;
  }

  Boot = SystemTable->BootServices;
  Status = Boot->HandleProtocol (ImageHandle, &gEfiShellParametersProtocolGuid, (VOID **)&Args);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Retry     = FALSE;
  TestRam   = FALSE;
  ResetType = EfiResetPlatformSpecific;
  if (Args->Argc == 2) {
    if (StrCmp (Args->Argv[1], L"-retry") == 0) {
      Retry = TRUE;
    } else if (StrCmp (Args->Argv[1], L"-ramtest") == 0) {
      TestRam = TRUE;
    } else if (StrCmp (Args->Argv[1], L"-qd1ram") == 0) {
      return A05CheckRamWrites (SystemTable, FALSE, FALSE);
    } else if (StrCmp (Args->Argv[1], L"-qd1fault") == 0) {
      return A05CheckRamWrites (SystemTable, TRUE, FALSE);
    } else if (StrCmp (Args->Argv[1], L"-qd1clock") == 0) {
      return A05CheckRamWrites (SystemTable, FALSE, TRUE);
    } else if (StrCmp (Args->Argv[1], L"-qd1clockfault") == 0) {
      return A05CheckRamWrites (SystemTable, TRUE, TRUE);
    } else if (StrCmp (Args->Argv[1], L"-strobe") == 0) {
      return A05StrobeTest (SystemTable);
    } else if (StrCmp (Args->Argv[1], L"-hs200") == 0) {
      return A05Hs200Test (SystemTable);
    } else if (StrCmp (Args->Argv[1], L"-linksim") == 0) {
      return A05LinkTest (SystemTable);
    } else if (StrCmp (Args->Argv[1], L"-timing") == 0) {
      return A05TimingTest (SystemTable);
    } else if (StrCmp (Args->Argv[1], L"-shutdown") == 0) {
      ResetType = EfiResetShutdown;
    } else if (StrCmp (Args->Argv[1], L"-cold") == 0) {
      ResetType = EfiResetCold;
    } else if (StrCmp (Args->Argv[1], L"-warm") == 0) {
      ResetType = EfiResetWarm;
    } else {
      return EFI_INVALID_PARAMETER;
    }
  } else if (Args->Argc != 1) {
    return EFI_INVALID_PARAMETER;
  }

  Status = Boot->HandleProtocol (ImageHandle, &gEfiLoadedImageProtocolGuid, (VOID **)&Loaded);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = Boot->LocateProtocol (&gA05MemoryReportProtocolGuid, NULL, (VOID **)&Snapshot);
  if (EFI_ERROR (Status) || (Snapshot == NULL) || (Snapshot->Signature != A05_REPORT_SIGNATURE)) {
    return EFI_NOT_READY;
  }

  Block = 0;
  Status = Boot->AllocatePages (AllocateAnyPages, EfiLoaderData, BLOCK_PAGES, &Block);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Report = (HANDOFF *)(UINTN)Block;
  // The self-test has unloaded. Preserve the map taken while it was running
  // separately from the new loader's final GetMemoryMap buffer.
  ZeroMem (Report, EFI_PAGE_SIZE);
  CopyMem (Report + 1, Snapshot, sizeof (*Snapshot));
  Report->Signature = SIGNATURE_64 ('A','0','5','E','B','S','0','1');
  Report->ImageBase = (UINTN)Loaded->ImageBase;
  Report->ImageSize = Loaded->ImageSize;
  Report->SystemTable = (UINTN)SystemTable;
  Status = FindDisplay (Boot, Report);
  if (!EFI_ERROR (Status)) {
    Status = Boot->CreateEvent (EVT_SIGNAL_EXIT_BOOT_SERVICES, TPL_NOTIFY, OnExit, Report, &Event);
  }

  if (EFI_ERROR (Status)) {
    Boot->FreePages (Block, BLOCK_PAGES);
    return Status;
  }

  SystemTable->ConOut->OutputString (SystemTable->ConOut, L"A05 loader  Leaving UEFI boot services.\r\n");
  __asm__ __volatile__ ("movz xzr, #0xa065\n\tmovk xzr, #0xc015, lsl #16" ::: "memory");
  Map = (EFI_MEMORY_DESCRIPTOR *)(UINTN)(Block + EFI_PAGE_SIZE);
  do {
    Report->MapBytes = MAP_CAPACITY;
    Status = Boot->GetMemoryMap (
                     &Report->MapBytes, Map, &Report->Key, &Report->DescriptorBytes, &Version
                     );
    if (EFI_ERROR (Status)) {
      break;
    }

    Report->Version = Version;
    if (Report->Attempts == 0) {
      Report->FirstKey = Report->Key;
      if (Retry) {
        // Deliberately change the map once to exercise the UEFI retry path.
        Status = Boot->AllocatePages (AllocateAnyPages, EfiLoaderData, 1, &Report->ExtraPage);
        if (EFI_ERROR (Status)) {
          break;
        }
      }
    }

    Report->Attempts++;
    Status = Boot->ExitBootServices (ImageHandle, Report->Key);
    if (Status != EFI_INVALID_PARAMETER) {
      break;
    }

    __asm__ __volatile__ ("movz xzr, #0xa066\n\tmovk xzr, #0xc016, lsl #16" ::: "memory");
  } while (Report->Attempts < 3);

  if (Report->Attempts == 0) {
    Boot->CloseEvent (Event);
    Boot->FreePages (Block, BLOCK_PAGES);
    return Status;
  }

  if (Status == EFI_SUCCESS) {
    __asm__ __volatile__ ("movz xzr, #0xa068\n\tmovk xzr, #0xc018, lsl #16" ::: "memory");
    if ((Report->Notifications != 1) || (SystemTable->BootServices != NULL) ||
        (SystemTable->ConOut != NULL) || (SystemTable->RuntimeServices == NULL)) {
      Status = EFI_COMPROMISED_DATA;
    } else {
      Status = SystemTable->RuntimeServices->GetTime (&Now, NULL);
      if (Status == EFI_SUCCESS) {
        Report->Year = Now.Year;
      }
    }
  }

  if ((Status == EFI_SUCCESS) && TestRam) {
    Status = A05TestFreeRam (Report, Map, Report->MapBytes, Report->DescriptorBytes);
  }

  // Explicit virtual power tests only. No reset on normal exit or error.
  if ((Status == EFI_SUCCESS) && (ResetType != EfiResetPlatformSpecific)) {
    __asm__ __volatile__ ("movz xzr, #0xa072\n\tmovk xzr, #0xc022, lsl #16" ::: "memory");
    SystemTable->RuntimeServices->ResetSystem (ResetType, EFI_SUCCESS, 0, NULL);
    Status = EFI_DEVICE_ERROR;
  }

  Finish (Report, Status);
  return EFI_ABORTED;
}
