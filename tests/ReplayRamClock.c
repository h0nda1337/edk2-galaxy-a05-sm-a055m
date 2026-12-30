// Run the lab Shell's actual private RAM I/O and verification code under
// qemu-aarch64. Only the timer, page allocation and console are provided.
#include "RamWrite.h"
#include <Library/TimerLib.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { BadEcho = 1, Down = 2, AllocFail = 4, FreeFail = 8, BadGap = 16, BadWindow = 32 };
typedef struct {
  UINT64 Hz, Flags, Length;
} INPUT;

static INPUT In;
static UINT64 Samples[3 * (3 * 3 + 2 * (16 + 128 + 256))];
static UINTN Current, Pages;
static UINT8 *Buffer;
static int Released, Properties;

UINT64 EFIAPI
GetPerformanceCounterProperties(UINT64 *first, UINT64 *last)
{
  if (Properties++ || !first || !last || Buffer) abort();
  *first = In.Flags & Down ? MAX_UINT64 : 0;
  *last = In.Flags & Down ? 0 : MAX_UINT64;
  return In.Hz;
}

UINT64 EFIAPI
GetPerformanceCounter(VOID)
{
  if (!Buffer || Current >= In.Length || Released) abort();
  if (!Current && (In.Flags & BadGap)) Buffer[0] ^= 1;
  // The final page of the 256 MiB aperture is outside all writes.
  if (Current + 1 == In.Length && (In.Flags & BadWindow))
    Buffer[EFI_PAGE_SIZE + SIZE_256MB - 1] ^= 1;
  return Samples[Current++];
}

static EFI_STATUS EFIAPI
Allocate(EFI_ALLOCATE_TYPE type, EFI_MEMORY_TYPE memory, UINTN pages, EFI_PHYSICAL_ADDRESS *base)
{
  UINTN bytes = pages * EFI_PAGE_SIZE;
  if (type != AllocateAnyPages || memory != EfiLoaderData || !base || Buffer || !Properties ||
      bytes != 289 * SIZE_1MB + 5 * SIZE_4KB) abort();
  if (In.Flags & AllocFail) return EFI_OUT_OF_RESOURCES;
  UINT8 *raw = aligned_alloc(EFI_PAGE_SIZE, bytes + 2 * EFI_PAGE_SIZE);
  if (!raw) abort();
  Buffer = raw + EFI_PAGE_SIZE;
  Pages = pages;
  memset(raw, 0x69, EFI_PAGE_SIZE);
  memset(Buffer + bytes, 0x96, EFI_PAGE_SIZE);
  *base = (UINTN)Buffer;
  return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI
Release(EFI_PHYSICAL_ADDRESS base, UINTN pages)
{
  if (!Buffer || base != (UINTN)Buffer || Pages != pages || Released) abort();
  UINT8 *raw = Buffer - EFI_PAGE_SIZE;
  UINTN bytes = Pages * EFI_PAGE_SIZE;
  for (UINTN i = 0; i < EFI_PAGE_SIZE; ++i)
    if (raw[i] != 0x69 || Buffer[bytes + i] != 0x96) abort();
  for (UINTN i = 0; i < bytes; i += sizeof(UINT64))
    if (*(UINT64 *)(Buffer + i)) abort();
  free(raw);
  Buffer = NULL;
  Released = 1;
  return In.Flags & FreeFail ? EFI_DEVICE_ERROR : EFI_SUCCESS;
}

static EFI_STATUS EFIAPI
Print(EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *out, CHAR16 *text)
{
  char s[80];
  UINTN i = 0;
  if (!out || !text) abort();
  while (text[i]) {
    if (text[i] > 127 || i >= sizeof(s)-1) abort();
    s[i] = (char)text[i];
    ++i;
  }
  s[i] = '\0';
  if (!Released && (strstr(s, "RAM HZ") || strstr(s, "RAM T ") || strstr(s, "VERIFIED"))) abort();
  fputs(s, stdout);
  return EFI_SUCCESS;
}

int main(void)
{
  EFI_BOOT_SERVICES boot = { .AllocatePages = Allocate, .FreePages = Release };
  EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL console = { .OutputString = Print };
  EFI_SYSTEM_TABLE table = { .BootServices = &boot, .ConOut = &console };
  while (fread(&In, 1, sizeof(In), stdin) == sizeof(In)) {
    if (In.Length > ARRAY_SIZE(Samples) || In.Flags >= 64 ||
        fread(Samples, sizeof(*Samples), In.Length, stdin) != In.Length) return 1;
    Current = Released = Properties = 0;
    EFI_STATUS s = A05CheckRamWrites(&table, (BOOLEAN)(In.Flags & BadEcho), TRUE);
    if (Buffer || Properties != 1 || Current != In.Length) abort();
    printf("END %llx %d %llu\n", (unsigned long long)s, Released, (unsigned long long)Current);
    fflush(stdout);
  }
  return ferror(stdin) != 0;
}
