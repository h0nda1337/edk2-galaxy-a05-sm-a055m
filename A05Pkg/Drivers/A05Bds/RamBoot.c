// Provide the unmodified initrd from the validated LK memory range to
// Linux's EFI stub. No QEMU file-system protocol or disk is involved.
#include "Bds.h"
#include <A05RamBoot.h>
#include <Guid/LinuxEfiInitrdMedia.h>
#include <Library/BaseMemoryLib.h>
#include <Library/DevicePathLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Protocol/LoadFile2.h>

typedef struct {
  VENDOR_DEVICE_PATH        Media;
  EFI_DEVICE_PATH_PROTOCOL  End;
} A05_INITRD_PATH;

typedef struct {
  MEMMAP_DEVICE_PATH        Location;
  EFI_DEVICE_PATH_PROTOCOL  End;
} A05_KERNEL_PATH;

STATIC A05_INITRD_PATH  mInitrdPath = {
  {
    { MEDIA_DEVICE_PATH, MEDIA_VENDOR_DP, { sizeof (VENDOR_DEVICE_PATH), 0 } },
    LINUX_EFI_INITRD_MEDIA_GUID
  },
  { END_DEVICE_PATH_TYPE, END_ENTIRE_DEVICE_PATH_SUBTYPE, { sizeof (EFI_DEVICE_PATH_PROTOCOL), 0 } }
};

STATIC A05_KERNEL_PATH  mKernelPath = {
  {
    { HARDWARE_DEVICE_PATH, HW_MEMMAP_DP, { sizeof (MEMMAP_DEVICE_PATH), 0 } },
    EfiBootServicesData,
    A05_RAM_KERNEL_BASE,
    A05_RAM_KERNEL_BASE + A05_RAM_KERNEL_SIZE - 1
  },
  { END_DEVICE_PATH_TYPE, END_ENTIRE_DEVICE_PATH_SUBTYPE, { sizeof (EFI_DEVICE_PATH_PROTOCOL), 0 } }
};

STATIC EFI_LOAD_FILE2_PROTOCOL  mInitrd;
STATIC EFI_HANDLE               mInitrdHandle;

STATIC
EFI_STATUS
EFIAPI
LoadInitrd (
  IN     EFI_LOAD_FILE2_PROTOCOL   *This,
  IN     EFI_DEVICE_PATH_PROTOCOL  *FilePath,
  IN     BOOLEAN                   BootPolicy,
  IN OUT UINTN                     *BufferSize,
  OUT    VOID                      *Buffer OPTIONAL
  )
{
  if ((This != &mInitrd) || (BufferSize == NULL) || (FilePath == NULL)) {
    return EFI_INVALID_PARAMETER;
  }

  if (BootPolicy) {
    return EFI_UNSUPPORTED;
  }

  if (!IsDevicePathEnd (FilePath) || (DevicePathNodeLength (FilePath) != sizeof (*FilePath))) {
    return EFI_NOT_FOUND;
  }

  if ((Buffer == NULL) || (*BufferSize < A05_LK_INITRD_SIZE)) {
    *BufferSize = A05_LK_INITRD_SIZE;
    return EFI_BUFFER_TOO_SMALL;
  }

  CopyMem (Buffer, (VOID *)(UINTN)A05_LK_INITRD_BASE, A05_LK_INITRD_SIZE);
  *BufferSize = A05_LK_INITRD_SIZE;
  __asm__ __volatile__ ("movz xzr, #0xa06e\n\tmovk xzr, #0xc01e, lsl #16" ::: "memory");
  return EFI_SUCCESS;
}

EFI_STATUS
A05LoadRamKernel (
  OUT EFI_HANDLE  *Child
  )
{
  EFI_STATUS  Status;
  UINTN       Size;
  UINT8       Guard;

  // Probe the failure paths before the kernel uses the same protocol.
  mInitrd.LoadFile = LoadInitrd;
  Size             = 1;
  Guard            = 0xA5;
  if ((LoadInitrd (&mInitrd, &mInitrdPath.End, TRUE, &Size, &Guard) != EFI_UNSUPPORTED) ||
      (LoadInitrd (&mInitrd, &mInitrdPath.Media.Header, FALSE, &Size, &Guard) != EFI_NOT_FOUND) ||
      (LoadInitrd (&mInitrd, &mInitrdPath.End, FALSE, &Size, &Guard) != EFI_BUFFER_TOO_SMALL) ||
      (Size != A05_LK_INITRD_SIZE) || (Guard != 0xA5)) {
    return EFI_PROTOCOL_ERROR;
  }

  Status = gBS->LoadImage (FALSE, gImageHandle, &mKernelPath.Location.Header,
                           (VOID *)(UINTN)A05_RAM_KERNEL_BASE, A05_RAM_KERNEL_SIZE, Child);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  return gBS->InstallMultipleProtocolInterfaces (
                &mInitrdHandle,
                &gEfiDevicePathProtocolGuid, &mInitrdPath,
                &gEfiLoadFile2ProtocolGuid, &mInitrd,
                NULL
                );
}

VOID
A05RemoveRamInitrd (
  VOID
  )
{
  if (mInitrdHandle != NULL) {
    if (!EFI_ERROR (gBS->UninstallMultipleProtocolInterfaces (
                            mInitrdHandle,
                            &gEfiDevicePathProtocolGuid, &mInitrdPath,
                            &gEfiLoadFile2ProtocolGuid, &mInitrd,
                            NULL
                            ))) {
      mInitrdHandle = NULL;
    }
  }
}
