// A private handshake in the last 64 bytes of the loader's report page.
// No memory is tested until QEMU's host has checked the final map.
#ifndef A05_HANDOFF_RAM_TEST_H
#define A05_HANDOFF_RAM_TEST_H

#include <Uefi.h>

typedef struct {
  UINT64           Signature;
  volatile UINT64  Stage;
  volatile UINT64  Command;
  UINT64           Written;
  UINT64           Read;
  UINT64           Failure;
  UINT64           Expected;
  UINT64           Actual;
} A05_RAM_TEST;

STATIC_ASSERT (sizeof (A05_RAM_TEST) == 64, "Host handshake size");

EFI_STATUS
A05TestFreeRam (
  IN VOID                   *Block,
  IN EFI_MEMORY_DESCRIPTOR  *Map,
  IN UINTN                  Length,
  IN UINTN                  Stride
  );

#endif
