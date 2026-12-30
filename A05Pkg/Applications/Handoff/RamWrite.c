// QEMU Shell only. Private, uninstalled Block I/O backed by a fresh RAM
// allocation. No device lookup, file paths, MMIO or persistent storage.
#include "RamWrite.h"
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/PcdLib.h>
#include <Library/PrintLib.h>
#include <Protocol/BlockIo.h>

#define SECTOR         512U
#define SPACE          SIZE_256MB
#define ROW_BYTES      SIZE_16MB
#define ALLOCATION     (SPACE + 2 * ROW_BYTES + SIZE_1MB + 5 * SIZE_4KB)
#define MEDIA_ID       0xA055D100U
#define FILL           0xCC
#define GUARD          0x5A
#define FINAL_CRC      0x7DC8F87FU

typedef struct {
  UINT8    *Space;
  UINT8    *Payload;
  UINT8    *Staged;
  UINT8    *Echo;
  UINT32   Offset[256];
  UINT32   Bytes;
  UINT32   Count;
  UINT32   Written;
  UINT32   Read;
  BOOLEAN  Flushed;
} RAM_TEST;

STATIC RAM_TEST               Test;
STATIC EFI_BLOCK_IO_PROTOCOL  Io;
STATIC EFI_BLOCK_IO_MEDIA     Media = {
  .MediaId      = MEDIA_ID,
  .MediaPresent = TRUE,
  .WriteCaching = TRUE,
  .BlockSize    = SECTOR,
  .LastBlock    = SPACE / SECTOR - 1
};

STATIC
BOOLEAN
GuardsIntact (
  VOID
  )
{
  CONST UINT8  *Gaps[] = {
    Test.Space - SIZE_4KB, Test.Payload - SIZE_4KB, Test.Staged - SIZE_4KB,
    Test.Echo - SIZE_4KB, Test.Echo + SIZE_1MB
  };
  UINTN  I;
  UINTN  J;

  for (I = 0; I < ARRAY_SIZE (Gaps); I++) {
    for (J = 0; J < SIZE_4KB; J++) {
      if (Gaps[I][J] != GUARD) {
        return FALSE;
      }
    }
  }
  return TRUE;
}

STATIC
BOOLEAN
Address (
  IN EFI_BLOCK_IO_PROTOCOL  *This,
  IN UINT32                 Id,
  IN EFI_LBA                Lba,
  IN UINTN                  Size,
  IN UINT32                 Index
  )
{
  return (This == &Io) && (Id == MEDIA_ID) && (Test.Space != NULL) &&
         (Index < Test.Count) && (Index < ARRAY_SIZE (Test.Offset)) &&
         (Size == Test.Bytes) && (Size > 0) && (Size <= SIZE_1MB) &&
         (Size % SECTOR == 0) && (Test.Count <= ROW_BYTES / Size) &&
         (Lba <= (SPACE - Size) / SECTOR) && (Lba * SECTOR == Test.Offset[Index]);
}

STATIC
EFI_STATUS
EFIAPI
Queue (
  IN EFI_BLOCK_IO_PROTOCOL  *This,
  IN UINT32                 Id,
  IN EFI_LBA                Lba,
  IN UINTN                  Size,
  IN VOID                   *Buffer
  )
{
  if (Test.Flushed || !Address (This, Id, Lba, Size, Test.Written) ||
      (Buffer != Test.Payload + Test.Written * Size)) {
    return EFI_INVALID_PARAMETER;
  }
  CopyMem (Test.Staged + Test.Written * Size, Buffer, Size);
  Test.Written++;
  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
EFIAPI
Commit (
  IN EFI_BLOCK_IO_PROTOCOL  *This
  )
{
  UINT32  I;

  if ((This != &Io) || (Test.Space == NULL) || Test.Flushed || (Test.Count == 0) ||
      (Test.Count > ARRAY_SIZE (Test.Offset)) || (Test.Written != Test.Count) || !GuardsIntact ()) {
    return EFI_NOT_READY;
  }
  for (I = 0; I < Test.Count; I++) {
    if (!Address (This, MEDIA_ID, Test.Offset[I] / SECTOR, Test.Bytes, I)) {
      return EFI_INVALID_PARAMETER;
    }
  }
  for (I = 0; I < Test.Count; I++) {
    CopyMem (Test.Space + Test.Offset[I], Test.Staged + I * Test.Bytes, Test.Bytes);
  }
  // A RAM copy only. This cannot model persistence or a cache flush on eMMC.
  Test.Flushed = TRUE;
  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
EFIAPI
ReadBack (
  IN EFI_BLOCK_IO_PROTOCOL  *This,
  IN UINT32                 Id,
  IN EFI_LBA                Lba,
  IN UINTN                  Size,
  OUT VOID                  *Buffer
  )
{
  if (!Test.Flushed || !Address (This, Id, Lba, Size, Test.Read) || (Buffer != Test.Echo)) {
    return EFI_INVALID_PARAMETER;
  }
  CopyMem (Buffer, Test.Space + Test.Offset[Test.Read], Size);
  Test.Read++;
  return EFI_SUCCESS;
}

STATIC EFI_BLOCK_IO_PROTOCOL  Io = {
  EFI_BLOCK_IO_PROTOCOL_REVISION, &Media, NULL, ReadBack, Queue, Commit
};

STATIC
VOID
Prepare (
  IN UINT32  Turn,
  IN UINT32  Bytes
  )
{
  UINT32  State;
  UINT32  I;
  UINT32  Page;

  Test.Bytes   = Bytes;
  Test.Count   = (Bytes == SIZE_4KB) ? 256 : ROW_BYTES / Bytes;
  Test.Written = 0;
  Test.Read    = 0;
  Test.Flushed = FALSE;
  // Same per-row seed, xorshift32 and relative placement as a05_read_bench.
  State = 0xA055C2D7U ^ (Turn << 24) ^ Bytes;
  for (I = 0; I < Test.Count * Bytes / sizeof (UINT32); I++) {
    State ^= State << 13;
    State ^= State >> 17;
    State ^= State << 5;
    ((UINT32 *)Test.Payload)[I] = State;
  }
  Page = 8191;
  for (I = 0; I < Test.Count; I++) {
    Page           = (Page * 1664525U + 1013904223U) & 0xFFFFU;
    Test.Offset[I] = (Bytes == SIZE_4KB) ? Page * SIZE_4KB : I * Bytes;
  }
}

STATIC
BOOLEAN
RejectsInvalidCalls (
  VOID
  )
{
  // First 1 MiB row starts at LBA zero. None of these calls may advance it.
  return (Io.FlushBlocks (&Io) == EFI_NOT_READY) &&
         (Io.ReadBlocks (&Io, MEDIA_ID, 0, Test.Bytes, Test.Echo) == EFI_INVALID_PARAMETER) &&
         (Io.WriteBlocks (&Io, 0, 0, Test.Bytes, Test.Payload) == EFI_INVALID_PARAMETER) &&
         (Io.WriteBlocks (&Io, MEDIA_ID, MAX_UINT64, Test.Bytes, Test.Payload) == EFI_INVALID_PARAMETER) &&
         (Io.WriteBlocks (&Io, MEDIA_ID, 1, Test.Bytes, Test.Payload) == EFI_INVALID_PARAMETER) &&
         (Io.WriteBlocks (&Io, MEDIA_ID, 0, 0, Test.Payload) == EFI_INVALID_PARAMETER) &&
         (Io.WriteBlocks (&Io, MEDIA_ID, 0, Test.Bytes, Test.Echo) == EFI_INVALID_PARAMETER) &&
         !Test.Flushed && (Test.Written == 0) && (Test.Read == 0);
}

STATIC
EFI_STATUS
RunRow (
  IN BOOLEAN  InjectError
  )
{
  UINT32   I;
  UINT32   Size;
  EFI_LBA  Lba;

  Size = Test.Bytes;
  for (I = 0; I < Test.Count; I++) {
    Lba = Test.Offset[I] / SECTOR;
    if (EFI_ERROR (Io.WriteBlocks (&Io, MEDIA_ID, Lba, Size, Test.Payload + I * Size))) {
      return EFI_DEVICE_ERROR;
    }
  }
  if (EFI_ERROR (Io.FlushBlocks (&Io)) || !Test.Flushed || (Test.Written != Test.Count) ||
      (Io.FlushBlocks (&Io) != EFI_NOT_READY)) {
    return EFI_DEVICE_ERROR;
  }

  if (InjectError) {
    Test.Space[Test.Offset[Test.Count - 1] + Size / 2] ^= 1;
  }
  for (I = 0; I < Test.Count; I++) {
    Lba = Test.Offset[I] / SECTOR;
    if (EFI_ERROR (Io.ReadBlocks (&Io, MEDIA_ID, Lba, Size, Test.Echo))) {
      return EFI_DEVICE_ERROR;
    }
    if (CompareMem (Test.Payload + I * Size, Test.Echo, Size) != 0) {
      return EFI_CRC_ERROR;
    }
  }
  return ((Test.Read == Test.Count) && GuardsIntact ()) ? EFI_SUCCESS : EFI_COMPROMISED_DATA;
}

EFI_STATUS
A05CheckRamWrites (
  IN EFI_SYSTEM_TABLE  *Table,
  IN BOOLEAN           InjectError
  )
{
  STATIC CONST UINT32  Sizes[] = { SIZE_1MB, SIZE_128KB, SIZE_4KB };
  EFI_PHYSICAL_ADDRESS Base;
  EFI_STATUS           Status;
  EFI_STATUS           Release;
  CHAR16               Line[80];
  UINT32               Turn;
  UINT32               Row;
  UINT32               Bytes;
  UINT32               Crc;
  UINT32               Checked;

  if (!FeaturePcdGet (PcdA05LabShell) || (Test.Space != NULL)) {
    return EFI_UNSUPPORTED;
  }
  Status = Table->BootServices->AllocatePages (AllocateAnyPages, EfiLoaderData,
                                              EFI_SIZE_TO_PAGES (ALLOCATION), &Base);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  Test.Space   = (UINT8 *)(UINTN)Base + SIZE_4KB;
  Test.Payload = Test.Space + SPACE + SIZE_4KB;
  Test.Staged  = Test.Payload + ROW_BYTES + SIZE_4KB;
  Test.Echo    = Test.Staged + ROW_BYTES + SIZE_4KB;
  SetMem (Test.Space - SIZE_4KB, SIZE_4KB, GUARD);
  SetMem (Test.Payload - SIZE_4KB, SIZE_4KB, GUARD);
  SetMem (Test.Staged - SIZE_4KB, SIZE_4KB, GUARD);
  SetMem (Test.Echo - SIZE_4KB, SIZE_4KB, GUARD);
  SetMem (Test.Echo + SIZE_1MB, SIZE_4KB, GUARD);
  SetMem (Test.Space, SPACE, FILL);

  Checked = 0;
  for (Turn = 1; Turn <= 3; Turn++) {
    for (Row = 0; Row < ARRAY_SIZE (Sizes); Row++) {
      Prepare (Turn, Sizes[Row]);
      if ((Checked == 0) && !RejectsInvalidCalls ()) {
        Status = EFI_COMPROMISED_DATA;
        goto Exit;
      }
      Status = RunRow (InjectError && (Turn == 3) && (Row == 2));
      if (EFI_ERROR (Status)) {
        if (Status == EFI_CRC_ERROR) {
          UnicodeSPrint (Line, sizeof (Line), L"A05 RAM MISMATCH %u %u %u\r\n",
                         Turn, Test.Bytes, Test.Read);
          Table->ConOut->OutputString (Table->ConOut, Line);
        }
        goto Exit;
      }
      Bytes    = Test.Count * Test.Bytes;
      Checked += Bytes;
      UnicodeSPrint (Line, sizeof (Line), L"A05 RAM ROW %u %u %u %08X %08X\r\n",
                     Turn, Test.Bytes, Test.Count, CalculateCrc32 (Test.Offset, Test.Count * sizeof (UINT32)),
                     CalculateCrc32 (Test.Payload, Bytes));
      Table->ConOut->OutputString (Table->ConOut, Line);
    }
  }

  Crc = CalculateCrc32 (Test.Space, SPACE);
  if (InjectError || (Checked != 99 * SIZE_1MB) || (Crc != FINAL_CRC)) {
    Status = EFI_COMPROMISED_DATA;
  }

Exit:
  ZeroMem ((VOID *)(UINTN)Base, ALLOCATION);
  ZeroMem (&Test, sizeof (Test));
  Release = Table->BootServices->FreePages (Base, EFI_SIZE_TO_PAGES (ALLOCATION));
  if (EFI_ERROR (Release)) {
    return Release;
  }
  if (!EFI_ERROR (Status)) {
    UnicodeSPrint (Line, sizeof (Line), L"A05 RAM VERIFIED %u BYTES %08X\r\n", Checked, Crc);
    Table->ConOut->OutputString (Table->ConOut, Line);
  }
  return Status;
}
