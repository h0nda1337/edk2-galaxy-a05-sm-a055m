// Single-mode GOP for the explicitly described, inherited linear surface.
#include <PiDxe.h>
#include <A05Display.h>
#include <Protocol/DevicePath.h>
#include <Library/A05EarlyMemoryLib.h>
#include <Library/FrameBufferBltLib.h>
#include <Library/HobLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/UefiBootServicesTableLib.h>

STATIC EFI_GRAPHICS_OUTPUT_MODE_INFORMATION  mInfo;
STATIC EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE     mMode;
STATIC FRAME_BUFFER_CONFIGURE                *mConfig;

STATIC
EFI_STATUS
EFIAPI
QueryMode (
  IN EFI_GRAPHICS_OUTPUT_PROTOCOL           *This,
  IN UINT32                                 Number,
  OUT UINTN                                 *Size,
  OUT EFI_GRAPHICS_OUTPUT_MODE_INFORMATION  **Info
  )
{
  if ((This == NULL) || (Number != 0) || (Size == NULL) || (Info == NULL)) {
    return EFI_INVALID_PARAMETER;
  }

  *Size = sizeof (mInfo);
  *Info = AllocateCopyPool (*Size, &mInfo);
  return (*Info != NULL) ? EFI_SUCCESS : EFI_OUT_OF_RESOURCES;
}

STATIC
BOOLEAN
Fits (
  IN UINTN  X,
  IN UINTN  Y,
  IN UINTN  Width,
  IN UINTN  Height
  )
{
  return (X < mInfo.HorizontalResolution) && (Y < mInfo.VerticalResolution) &&
         (Width <= mInfo.HorizontalResolution - X) && (Height <= mInfo.VerticalResolution - Y);
}

STATIC
BOOLEAN
FitsBuffer (
  IN EFI_GRAPHICS_OUTPUT_BLT_PIXEL  *Buffer,
  IN UINTN                          X,
  IN UINTN                          Y,
  IN UINTN                          Width,
  IN UINTN                          Height,
  IN UINTN                          Delta
  )
{
  UINTN  LastByte;
  UINTN  Available;

  // Width and Height are already bounded by the display side of this blit.
  // A caller owns the buffer. Check the pitch and all address arithmetic.
  if (Delta == 0) {
    Delta = Width * sizeof (*Buffer);
  }

  if ((Delta / sizeof (*Buffer) < Width) || (X > Delta / sizeof (*Buffer) - Width) ||
      (Y > MAX_UINTN - (Height - 1))) {
    return FALSE;
  }

  LastByte = (X + Width) * sizeof (*Buffer) - 1;
  Available = MAX_UINTN - (UINTN)Buffer;
  return (LastByte <= Available) && (Y + (Height - 1) <= (Available - LastByte) / Delta);
}

STATIC
EFI_STATUS
EFIAPI
Blt (
  IN EFI_GRAPHICS_OUTPUT_PROTOCOL           *This,
  IN OUT EFI_GRAPHICS_OUTPUT_BLT_PIXEL      *Buffer OPTIONAL,
  IN EFI_GRAPHICS_OUTPUT_BLT_OPERATION      Operation,
  IN UINTN                                  SourceX,
  IN UINTN                                  SourceY,
  IN UINTN                                  DestinationX,
  IN UINTN                                  DestinationY,
  IN UINTN                                  Width,
  IN UINTN                                  Height,
  IN UINTN                                  Delta
  )
{
  EFI_TPL        Tpl;
  RETURN_STATUS  Status;

  if ((This == NULL) || ((UINTN)Operation >= EfiGraphicsOutputBltOperationMax) ||
      ((Buffer == NULL) && (Operation != EfiBltVideoToVideo)) || (Width == 0) || (Height == 0) ||
      (((Operation == EfiBltVideoToBltBuffer) || (Operation == EfiBltVideoToVideo)) &&
       !Fits (SourceX, SourceY, Width, Height)) ||
      ((Operation != EfiBltVideoToBltBuffer) && !Fits (DestinationX, DestinationY, Width, Height))) {
    return EFI_INVALID_PARAMETER;
  }

  if (((Operation == EfiBltBufferToVideo) &&
       !FitsBuffer (Buffer, SourceX, SourceY, Width, Height, Delta)) ||
      ((Operation == EfiBltVideoToBltBuffer) &&
       !FitsBuffer (Buffer, DestinationX, DestinationY, Width, Height, Delta))) {
    return EFI_INVALID_PARAMETER;
  }

  Tpl = gBS->RaiseTPL (TPL_NOTIFY);
  Status = FrameBufferBlt (mConfig, Buffer, Operation, SourceX, SourceY, DestinationX,
                           DestinationY, Width, Height, Delta);
  gBS->RestoreTPL (Tpl);
  return Status;
}

STATIC
EFI_STATUS
EFIAPI
SetMode (
  IN EFI_GRAPHICS_OUTPUT_PROTOCOL  *This,
  IN UINT32                        Number
  )
{
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL  Black = { 0, 0, 0, 0 };

  if (Number != 0) {
    return EFI_UNSUPPORTED;
  }

  return Blt (This, &Black, EfiBltVideoFill, 0, 0, 0, 0,
              mInfo.HorizontalResolution, mInfo.VerticalResolution, 0);
}

STATIC EFI_GRAPHICS_OUTPUT_PROTOCOL  mGop = { QueryMode, SetMode, Blt, &mMode };
STATIC struct {
  VENDOR_DEVICE_PATH        Vendor;
  EFI_DEVICE_PATH_PROTOCOL  End;
} mPath = {
  { { HARDWARE_DEVICE_PATH, HW_VENDOR_DP, { sizeof (VENDOR_DEVICE_PATH), 0 } }, { 0 } },
  { END_DEVICE_PATH_TYPE, END_ENTIRE_DEVICE_PATH_SUBTYPE, { sizeof (EFI_DEVICE_PATH_PROTOCOL), 0 } }
};

EFI_STATUS
EFIAPI
A05InstallGop (
  IN EFI_HANDLE        ImageHandle,
  IN EFI_SYSTEM_TABLE  *SystemTable
  )
{
  VOID              *FbHob;
  VOID              *ModeHob;
  A05_DISPLAY_MODE  *Mode;
  A05_MEMORY_RANGE  *Fb;
  UINTN             Bytes;
  EFI_HANDLE        Handle;
  EFI_STATUS        Status;
  VOID              *Pixels;

  (VOID)ImageHandle;
  (VOID)SystemTable;
  FbHob = GetFirstGuidHob (&gA05DiagnosticFramebufferGuid);
  ModeHob = GetFirstGuidHob (&gA05GopModeGuid);
  if ((FbHob == NULL) || (ModeHob == NULL) || (GET_GUID_HOB_DATA_SIZE (FbHob) != sizeof (*Fb)) ||
      (GET_GUID_HOB_DATA_SIZE (ModeHob) != sizeof (*Mode))) {
    return EFI_UNSUPPORTED;
  }

  Fb = GET_GUID_HOB_DATA (FbHob);
  Mode = GET_GUID_HOB_DATA (ModeHob);
  if ((Fb->Base != A05_LK_FB_BASE) || (Fb->Size != A05_LK_FB_SIZE) ||
      (Mode->Width != 720) || (Mode->Height != 1600) || (Mode->Stride < 4 * Mode->Width) ||
      ((Mode->Stride & 3) != 0) || ((UINT64)Mode->Height * Mode->Stride != Mode->Size) ||
      (Mode->Size > Fb->Size)) {
    return EFI_COMPROMISED_DATA;
  }

  mInfo.HorizontalResolution = Mode->Width;
  mInfo.VerticalResolution   = Mode->Height;
  mInfo.PixelsPerScanLine    = Mode->Stride / 4;
  mInfo.PixelFormat          = PixelBlueGreenRedReserved8BitPerColor;
  mMode.MaxMode              = 1;
  mMode.Info                 = &mInfo;
  mMode.SizeOfInfo           = sizeof (mInfo);
  mMode.FrameBufferBase      = Fb->Base;
  mMode.FrameBufferSize      = Mode->Size;
  Pixels = (VOID *)(UINTN)Fb->Base;
  Bytes = 0;
  if (FrameBufferBltConfigure (Pixels, &mInfo, NULL, &Bytes) != RETURN_BUFFER_TOO_SMALL) {
    return EFI_UNSUPPORTED;
  }

  mConfig = AllocatePool (Bytes);
  if (mConfig == NULL) {
    return EFI_OUT_OF_RESOURCES;
  }

  Status = FrameBufferBltConfigure (Pixels, &mInfo, mConfig, &Bytes);
  if (!EFI_ERROR (Status)) {
    mPath.Vendor.Guid = gA05GopModeGuid;
    Handle = NULL;
    Status = gBS->InstallMultipleProtocolInterfaces (
                    &Handle,
                    &gEfiDevicePathProtocolGuid, &mPath,
                    &gEfiGraphicsOutputProtocolGuid, &mGop,
                    NULL
                    );
  }

  if (EFI_ERROR (Status)) {
    FreePool (mConfig);
  }

  return Status;
}
