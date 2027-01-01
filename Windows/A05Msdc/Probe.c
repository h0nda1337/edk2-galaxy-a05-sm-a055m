// ARM64 WinPE test only. Opens the emulated disk with GENERIC_READ.
// Run inside an isolated QEMU guest, from its X: RAM disk.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winioctl.h>
#include "Msdc.h"

static BYTE block[A05_MAX_BYTES];
static union { STORAGE_DEVICE_DESCRIPTOR descriptor; BYTE data[1024]; } id;

static int field(DWORD offset, const char *expected, DWORD size)
{
    if (!offset || offset >= size) return 0;
    while (offset < size && *expected) {
        if (id.data[offset++] != (BYTE)*expected++) return 0;
    }
    while (offset < size && id.data[offset] == ' ') ++offset;
    return !*expected && offset < size && !id.data[offset];
}

static int readAt(HANDLE disk, DWORD sector, DWORD count)
{
    static LARGE_INTEGER at;
    static DWORD bytes;
    if (!count || count > A05_MAX_SECTORS || sector > A05_SECTORS - count) return 0;
    at.QuadPart = (LONGLONG)sector * A05_SECTOR_SIZE;
    return SetFilePointerEx(disk, at, NULL, FILE_BEGIN) &&
           ReadFile(disk, block, count * A05_SECTOR_SIZE, &bytes, NULL) &&
           bytes == count * A05_SECTOR_SIZE;
}

static int pattern(HANDLE disk, DWORD sector, DWORD count)
{
    if (!readAt(disk, sector, count)) return 0;
    for (DWORD i = 0; i < count * A05_SECTOR_SIZE; ++i) {
        DWORD x = sector * A05_SECTOR_SIZE + i;
        BYTE expected = (BYTE)((x * 73U) ^ (x >> 3) ^ (x >> 8) ^ (x >> 16) ^ 0xadU);
        if (block[i] != expected) return 0;
    }
    return 1;
}

static int verify(HANDLE disk)
{
    static DWORD bytes;
    static GET_LENGTH_INFORMATION length;
    static STORAGE_PROPERTY_QUERY query = {StorageDeviceProperty, PropertyStandardQuery, {0}};
    if (!DeviceIoControl(disk, IOCTL_STORAGE_QUERY_PROPERTY, &query, sizeof(query),
                         &id, sizeof(id), &bytes, NULL) ||
        bytes < sizeof(STORAGE_DEVICE_DESCRIPTOR) || bytes > sizeof(id) ||
        !field(id.descriptor.VendorIdOffset, "A05LAB", bytes) ||
        !field(id.descriptor.ProductIdOffset, "MSDC PIO RO", bytes)) return 3;
    if (!DeviceIoControl(disk, IOCTL_DISK_GET_LENGTH_INFO, NULL, 0, &length,
                         sizeof(length), &bytes, NULL) ||
        bytes != sizeof(length) || length.Length.QuadPart != (LONGLONG)A05_SECTORS * 512) return 4;
    if (!readAt(disk, 1, 1) || block[0] != 'E' || block[1] != 'F' || block[2] != 'I') return 5;
    if (!readAt(disk, A05_SECTORS - 1, 1) || block[0] != 'E' ||
        block[1] != 'F' || block[2] != 'I') return 6;
    // The private fixture contains a known 512 KiB pattern in the gap before the ESP.
    for (DWORD i = 0; i < 8; ++i) {
        if (!pattern(disk, 128 + i * 128, 128)) return 7;
    }
    for (DWORD i = 0; i < 32; ++i) {
        if (!pattern(disk, 128 + ((i * 37 + 11) & 127) * 8, 8)) return 8;
    }
    if (!readAt(disk, 2048, 1) || block[510] != 0x55 || block[511] != 0xaa) return 9;
    if (!readAt(disk, 60000000, 8)) return 10;
    for (DWORD i = 0; i < 4096; ++i) if (block[i]) return 11;
    if (DeviceIoControl(disk, IOCTL_DISK_IS_WRITABLE, NULL, 0, NULL, 0, &bytes, NULL) ||
        GetLastError() != ERROR_WRITE_PROTECT) return 12;
    return 0;
}

void WINAPI start(void)
{
    static WCHAR drive[4];
    if (GetEnvironmentVariableW(L"SystemDrive", drive, 4) != 2 ||
        drive[0] != L'X' || drive[1] != L':') ExitProcess(1);
    HANDLE disk = CreateFileW(L"\\\\.\\PhysicalDrive0", GENERIC_READ,
                              FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                              OPEN_EXISTING, FILE_FLAG_NO_BUFFERING, NULL);
    if (disk == INVALID_HANDLE_VALUE) ExitProcess(2);
    int code = verify(disk);
    CloseHandle(disk);
    ExitProcess((UINT)code);
}
