// Entry from the QEMU-only console profiles after the EFI diagnostic has returned.
#include "Bds.h"
#include <Protocol/GraphicsOutput.h>
#include <Protocol/LoadedImage.h>
#include <Library/A05EarlyMemoryLib.h>
#include <Library/PcdLib.h>
#include <Library/PrintLib.h>
#include <Library/UefiBootServicesTableLib.h>

STATIC
EFI_STATUS
ConnectOutput (
  IN EFI_HANDLE  Handle,
  IN BOOLEAN     Terminal
  )
{
  EFI_STATUS  Status;

  if (Terminal) {
    Status = gBS->InstallMultipleProtocolInterfaces (
                    &Handle, &gEfiConsoleInDeviceGuid, NULL, &gEfiConsoleOutDeviceGuid, NULL,
                    &gEfiStandardErrorDeviceGuid, NULL, NULL
                    );
  } else {
    Status = gBS->InstallMultipleProtocolInterfaces (
                    &Handle, &gEfiConsoleOutDeviceGuid, NULL,
                    &gEfiStandardErrorDeviceGuid, NULL, NULL
                    );
  }

  return EFI_ERROR (Status) ? Status : gBS->ConnectController (Handle, NULL, NULL, FALSE);
}

STATIC
EFI_STATUS
ConnectConsole (
  VOID
  )
{
  EFI_GRAPHICS_OUTPUT_PROTOCOL  *Graphics;
  EFI_HANDLE                    *Handles;
  EFI_HANDLE                    Screen;
  EFI_HANDLE                    Terminal;
  UINTN                         Count;
  UINTN                         Index;
  EFI_STATUS                    Status;
  UINTN                         Columns;
  UINTN                         Rows;

  // Exclude ConSplitter's virtual handles when connecting the two endpoints.
  Screen = NULL;
  Status = gBS->LocateHandleBuffer (ByProtocol, &gEfiGraphicsOutputProtocolGuid, NULL, &Count, &Handles);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  for (Index = 0; Index < Count; Index++) {
    Status = gBS->HandleProtocol (Handles[Index], &gEfiGraphicsOutputProtocolGuid, (VOID **)&Graphics);
    if (!EFI_ERROR (Status) && (Handles[Index] != gST->ConsoleOutHandle) &&
        (Graphics->Mode != NULL) && (Graphics->Mode->FrameBufferBase == A05_LK_FB_BASE)) {
      Screen = Handles[Index];
      break;
    }
  }

  gBS->FreePool (Handles);
  if (Screen == NULL) {
    return EFI_NOT_FOUND;
  }

  Status = gBS->ConnectController (Screen, NULL, NULL, FALSE);
  if (!EFI_ERROR (Status)) {
    Status = ConnectOutput (Screen, FALSE);
  }

  if (EFI_ERROR (Status)) {
    return Status;
  }

  __asm__ __volatile__ ("movz xzr, #0xa061\n\tmovk xzr, #0xc011, lsl #16" ::: "memory");
  Status = gBS->LocateHandleBuffer (ByProtocol, &gEfiSerialIoProtocolGuid, NULL, &Count, &Handles);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = (Count == 1) ? gBS->ConnectController (Handles[0], NULL, NULL, FALSE) : EFI_NOT_FOUND;
  gBS->FreePool (Handles);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Terminal = NULL;
  Status = gBS->LocateHandleBuffer (ByProtocol, &gEfiSimpleTextInProtocolGuid, NULL, &Count, &Handles);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  for (Index = 0; Index < Count; Index++) {
    if (Handles[Index] != gST->ConsoleInHandle) {
      Terminal = Handles[Index];
      break;
    }
  }

  gBS->FreePool (Handles);
  if (Terminal == NULL) {
    return EFI_NOT_FOUND;
  }

  Status = ConnectOutput (Terminal, TRUE);
  if (EFI_ERROR (Status) || (gST->ConIn == NULL) || (gST->ConOut == NULL) || (gST->StdErr == NULL)) {
    return EFI_NOT_READY;
  }

  // Select a common mode only after both devices have joined ConSplitter.
  for (Index = 0; Index < (UINTN)gST->ConOut->Mode->MaxMode; Index++) {
    Status = gST->ConOut->QueryMode (gST->ConOut, Index, &Columns, &Rows);
    if (!EFI_ERROR (Status) && (Columns == 80) && (Rows == 50)) {
      Status = gST->ConOut->SetMode (gST->ConOut, Index);
      break;
    }
  }

  if (EFI_ERROR (Status) || (Index >= (UINTN)gST->ConOut->Mode->MaxMode)) {
    return EFI_UNSUPPORTED;
  }

  __asm__ __volatile__ ("movz xzr, #0xa062\n\tmovk xzr, #0xc012, lsl #16" ::: "memory");
  return EFI_SUCCESS;
}

EFI_STATUS
A05StartLabConsole (
  IN CONST A05_MEMORY_REPORT  *Report
  )
{
  STATIC CHAR16                        Options[] = L"Shell.efi -nostartup -nomap";
  EFI_LOADED_IMAGE_PROTOCOL            *Loaded;
  EFI_STATUS                           Status;
  EFI_HANDLE                           Child;
  CHAR16                               Line[96];
  VOID                                 *Collation;

  // The Shell consults Unicode collation while registering its commands.
  Status = gBS->LocateProtocol (&gEfiUnicodeCollation2ProtocolGuid, NULL, &Collation);
  if (EFI_ERROR (Status) || (Collation == NULL)) {
    return EFI_NOT_READY;
  }

  Status = ConnectConsole ();
  if (EFI_ERROR (Status)) {
    return Status;
  }

  gST->ConOut->SetAttribute (gST->ConOut, EFI_LIGHTCYAN);
  gST->ConOut->ClearScreen (gST->ConOut);
  gST->ConOut->OutputString (gST->ConOut, L"Galaxy A05  SM-A055M     EDK II     QEMU AArch64\r\n");
  gST->ConOut->SetAttribute (gST->ConOut, EFI_LIGHTGRAY);
  UnicodeSPrint (Line, sizeof (Line), L"RAM  %Lu banks   %Lu MiB described   %Lu MiB free at self-test\r\n\r\n",
                 Report->Inventory.Banks, Report->Inventory.DeclaredBytes >> 20,
                 Report->FreePages >> 8);
  gST->ConOut->OutputString (gST->ConOut, Line);

  if (FeaturePcdGet (PcdA05LabLinux)) {
    Status = A05BootVirtualLinux (Report);
    UnicodeSPrint (Line, sizeof (Line), L"A05 Linux returned  %r\r\n", Status);
    gST->ConOut->OutputString (gST->ConOut, Line);
    return EFI_ERROR (Status) ? Status : EFI_ABORTED;
  }

  Status = A05LoadFirmwareApp (&gUefiShellFileGuid, &Child);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = gBS->HandleProtocol (Child, &gEfiLoadedImageProtocolGuid, (VOID **)&Loaded);
  if (EFI_ERROR (Status)) {
    gBS->UnloadImage (Child);
    return Status;
  }

  // Connect only the firmware volume which supplied Shell.efi. The lab
  // image has no storage bus drivers. Its FV file system is read-only.
  if (Loaded->DeviceHandle == NULL) {
    gBS->UnloadImage (Child);
    return EFI_NOT_FOUND;
  }

  Status = gBS->ConnectController (Loaded->DeviceHandle, NULL, NULL, FALSE);
  if (!EFI_ERROR (Status)) {
    Status = gBS->OpenProtocol (
                    Loaded->DeviceHandle, &gEfiSimpleFileSystemProtocolGuid, NULL,
                    NULL, NULL, EFI_OPEN_PROTOCOL_TEST_PROTOCOL
                    );
  }

  if (EFI_ERROR (Status)) {
    gBS->UnloadImage (Child);
    return Status;
  }

  Loaded->LoadOptions = Options;
  Loaded->LoadOptionsSize = sizeof (Options);
  __asm__ __volatile__ ("movz xzr, #0xa063\n\tmovk xzr, #0xc013, lsl #16" ::: "memory");
  Status = gBS->StartImage (Child, NULL, NULL);
  if (!EFI_ERROR (Status)) {
    gST->ConOut->OutputString (gST->ConOut, L"\r\nA05 BDS  Shell returned successfully.\r\n");
    __asm__ __volatile__ ("movz xzr, #0xa064\n\tmovk xzr, #0xc014, lsl #16" ::: "memory");
  }

  return Status;
}
