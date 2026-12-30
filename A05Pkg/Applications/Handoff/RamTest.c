// This file is linked only into the QEMU Shell loader. It runs after a
// successful ExitBootServices, with a private host handshake at each stop.
#include "RamTest.h"
#include <Library/BaseLib.h>

#define FIRST_BYTE  0x40000000ULL
#define LIMIT       0x140000000ULL
#define PATTERN     0xA53C69F07E128BD4ULL

STATIC
BOOLEAN
CheckMap (
  IN EFI_MEMORY_DESCRIPTOR  *Map,
  IN UINTN                  Length,
  IN UINTN                  Stride
  )
{
  EFI_MEMORY_DESCRIPTOR  *Item;
  EFI_MEMORY_DESCRIPTOR  *Other;
  UINTN                  Offset;
  UINTN                  Index;
  UINT64                 End;
  UINT64                 Pages;

  if ((Length == 0) || (Length > SIZE_64KB) || (Stride < sizeof (*Map)) ||
      ((Stride & 7) != 0) || (Length % Stride != 0)) {
    return FALSE;
  }

  Pages = 0;
  for (Offset = 0; Offset < Length; Offset += Stride) {
    Item = (EFI_MEMORY_DESCRIPTOR *)((UINT8 *)Map + Offset);
    if ((Item->PhysicalStart < FIRST_BYTE) || (Item->PhysicalStart >= LIMIT) ||
        ((Item->PhysicalStart & EFI_PAGE_MASK) != 0) || (Item->VirtualStart != 0) ||
        (Item->NumberOfPages == 0) ||
        (Item->NumberOfPages > ((LIMIT - Item->PhysicalStart) >> EFI_PAGE_SHIFT))) {
      return FALSE;
    }

    End = Item->PhysicalStart + EFI_PAGES_TO_SIZE (Item->NumberOfPages);
    for (Index = 0; Index < Offset; Index += Stride) {
      Other = (EFI_MEMORY_DESCRIPTOR *)((UINT8 *)Map + Index);
      if ((Other->PhysicalStart < End) &&
          (Item->PhysicalStart < Other->PhysicalStart + EFI_PAGES_TO_SIZE (Other->NumberOfPages))) {
        return FALSE;
      }
    }

    if (Item->Type == EfiConventionalMemory) {
      if ((Item->Attribute & (EFI_MEMORY_RUNTIME | EFI_MEMORY_RP | EFI_MEMORY_RO | EFI_MEMORY_WP)) != 0) {
        return FALSE;
      }

      Pages += Item->NumberOfPages;
    }
  }

  return Pages != 0;
}

STATIC
EFI_STATUS
Sweep (
  IN     EFI_MEMORY_DESCRIPTOR  *Map,
  IN     UINTN                  Length,
  IN     UINTN                  Stride,
  IN     UINTN                  Pass,
  IN OUT A05_RAM_TEST           *Test
  )
{
  EFI_MEMORY_DESCRIPTOR  *Item;
  volatile UINT64        *Word;
  UINTN                  Offset;
  UINT64                 Start;
  UINT64                 Address;
  UINT64                 Bytes;
  UINT64                 Expected;
  UINT64                 Actual;

  for (Offset = 0; Offset < Length; Offset += Stride) {
    Item = (EFI_MEMORY_DESCRIPTOR *)((UINT8 *)Map + Offset);
    if (Item->Type != EfiConventionalMemory) {
      continue;
    }

    Start = Item->PhysicalStart;
    Bytes = EFI_PAGES_TO_SIZE (Item->NumberOfPages);
    for (Address = Start; Address < Start + Bytes; Address += sizeof (*Word)) {
      Word     = (volatile UINT64 *)(UINTN)Address;
      Expected = Address ^ PATTERN;
      if (Pass == 0) {
        *Word = Expected;
        continue;
      }

      if (Pass == 2) {
        Expected = ~Expected;
      }

      Actual = *Word;
      if (Actual != Expected) {
        Test->Read    += Address - Start + sizeof (*Word);
        Test->Written += (Pass == 1) ? Address - Start : 0;
        Test->Failure  = Address;
        Test->Expected = Expected;
        Test->Actual   = Actual;
        Test->Stage    = 4;
        return EFI_DEVICE_ERROR;
      }

      if (Pass == 1) {
        *Word = ~Expected;
      }
    }

    Test->Written += (Pass != 2) ? Bytes : 0;
    Test->Read    += (Pass != 0) ? Bytes : 0;
  }

  MemoryFence ();
  return EFI_SUCCESS;
}

EFI_STATUS
A05TestFreeRam (
  IN VOID                   *Block,
  IN EFI_MEMORY_DESCRIPTOR  *Map,
  IN UINTN                  Length,
  IN UINTN                  Stride
  )
{
  EFI_STATUS    Status;
  A05_RAM_TEST  *Test;

  if (!CheckMap (Map, Length, Stride)) {
    return EFI_COMPROMISED_DATA;
  }

  Test = (A05_RAM_TEST *)((UINT8 *)Block + EFI_PAGE_SIZE - sizeof (*Test));
  Test->Signature = SIGNATURE_64 ('A','0','5','R','W','0','0','1');
  Test->Stage     = 1;
  // Keep X19 stable until the host locates the report and confirms the map.
  __asm__ __volatile__ (
    "dsb sy\n\tmov x19, %0\n\t"
    "movz xzr, #0xa070\n\tmovk xzr, #0xc020, lsl #16\n\t"
    "1: ldar x9, [%1]\n\tcbz x9, 1b"
    :: "r" (Block), "r" (&Test->Command) : "x9", "x19", "memory");
  if (Test->Command != 1) {
    return EFI_ABORTED;
  }

  Status = Sweep (Map, Length, Stride, 0, Test);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Test->Stage = 2;
  // All ranges are live together. The monitor checks every written word
  // before starting the guest's verification and complementary pass.
  __asm__ __volatile__ (
    "dsb sy\n\tmov x19, %0\n\t"
    "movz xzr, #0xa071\n\tmovk xzr, #0xc021, lsl #16\n\t"
    "1: ldar x9, [%1]\n\tcmp x9, #1\n\tb.eq 1b"
    :: "r" (Block), "r" (&Test->Command) : "x9", "x19", "cc", "memory");
  if (Test->Command != 2) {
    return EFI_ABORTED;
  }

  Status = Sweep (Map, Length, Stride, 1, Test);
  if (!EFI_ERROR (Status)) {
    Status = Sweep (Map, Length, Stride, 2, Test);
    if (!EFI_ERROR (Status)) {
      Test->Stage = 3;
    }
  }

  return Status;
}
