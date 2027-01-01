#ifndef A05_VIRTUAL_OVERLAY
#error Select a virtual fixture with tools/build_windows_board.py
#endif


/* Linked only in the virtual machines. The physical benchmark refuses
   arbitrary sectors. This front end can read only the synthetic GPT fixtures,
   with a virtual-only MMIO page and a host signature outside the SoC map. */
#include <Protocol/BlockIo.h>
#include <Protocol/DevicePath.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/UefiLib.h>
#include <Library/MemoryAllocationLib.h>
#define LAB_CAPACITY 122142720U
#if A05_VIRTUAL_OVERLAY
#define LAB_TAG      0x41303557U
#else
#define LAB_HEAD     (1052672U-33U)
#define LAB_TAG      0x41303556U
#endif
STATIC A05_CARD FakeCard;
STATIC UINT8 *Stage;
STATIC EFI_HANDLE CardHandle;
STATIC EFI_BLOCK_IO_MEDIA Media;
STATIC EFI_BLOCK_IO_PROTOCOL Virtual;
#pragma pack(1)
STATIC struct {
  VENDOR_DEVICE_PATH Card;
  EFI_DEVICE_PATH_PROTOCOL End;
} FakePath = {
  {{HARDWARE_DEVICE_PATH, HW_VENDOR_DP, {sizeof (VENDOR_DEVICE_PATH), 0}},
   {0x4e639f1d,0x0538,0x4ae2,{0x85,0xa0,0x03,0x41,0xd0,0x63,0x15,0x21}}},
  {END_DEVICE_PATH_TYPE, END_ENTIRE_DEVICE_PATH_SUBTYPE, {sizeof (EFI_DEVICE_PATH_PROTOCOL),0}}
};
#pragma pack()
STATIC
EFI_STATUS EFIAPI
LabReset (EFI_BLOCK_IO_PROTOCOL *This, BOOLEAN Extended)
{
  (VOID)Extended;
  return This == &Virtual && FakeCard.Open && !FakeCard.Failure ? EFI_SUCCESS : EFI_DEVICE_ERROR;
}
STATIC
EFI_STATUS EFIAPI
LabRead (EFI_BLOCK_IO_PROTOCOL *This, UINT32 Id, EFI_LBA Lba, UINTN Bytes, VOID *Dest)
{
  UINTN Left;
  UINTN Batch;
  UINT8 *Next;
  if (This != &Virtual || !FakeCard.Open || FakeCard.Failure || Stage == NULL) {
    return EFI_DEVICE_ERROR;
  }
  if (Id != Media.MediaId) {
    return EFI_MEDIA_CHANGED;
  }
  if ((Bytes & 511) != 0) {
    return EFI_BAD_BUFFER_SIZE;
  }
  if (!Bytes) {
    return EFI_SUCCESS;
  }
  Left = Bytes / 512;
#if A05_VIRTUAL_OVERLAY
  if (Dest == NULL || Lba >= LAB_CAPACITY || Left > LAB_CAPACITY - Lba) {
#else
  if (Dest == NULL || Lba >= LAB_CAPACITY || Left > LAB_CAPACITY - Lba ||
      ((Lba + Left > LAB_HEAD) && (Lba < LAB_CAPACITY - 33U))) {
#endif
    return EFI_INVALID_PARAMETER;
  }
  Next = Dest;
  while (Left > 0) {
    Batch = MIN (128, Left);
    if (!Fetch (&FakeCard, (UINT32)Lba, (UINT32)Batch, Stage, FALSE)) {
      return EFI_DEVICE_ERROR;
    }
    CopyMem (Next, Stage, Batch * 512);
    Next += Batch * 512;
    Left -= Batch;
    Lba += Batch;
  }
  return EFI_SUCCESS;
}
STATIC
EFI_STATUS EFIAPI
LabRejectWrite (EFI_BLOCK_IO_PROTOCOL *This, UINT32 Id, EFI_LBA Lba, UINTN Bytes, VOID *Src)
{
  (VOID)This;
  (VOID)Id;
  (VOID)Lba;
  (VOID)Bytes;
  (VOID)Src;
  return EFI_WRITE_PROTECTED;
}
STATIC
EFI_STATUS EFIAPI
LabFlush (EFI_BLOCK_IO_PROTOCOL *This)
{
  return LabReset (This, FALSE);
}
EFI_STATUS
A05InstallVirtualPio (VOID)
{
  EFI_STATUS Status;
  UINT32 Proof[128];
  if (A05_MSDC0_BASE != 0x0ba00000U || MmioRead32 (A05_MSDC0_BASE+0xf8) != LAB_TAG) {
    return EFI_NOT_FOUND;
  }
  if (!A05CardOpen (&FakeCard) || FakeCard.SectorCount != LAB_CAPACITY) {
    Print (L"A05 LAB identify %a\r\n", FakeCard.Failure);
    return EFI_DEVICE_ERROR;
  }
  Stage = AllocatePool (SIZE_64KB);
  if (!Stage) {
    A05CardClose (&FakeCard);
    return EFI_OUT_OF_RESOURCES;
  }
  Media.MediaId=7;
  Media.MediaPresent=TRUE;
  Media.ReadOnly=TRUE;
  Media.BlockSize=512;
  Media.IoAlign=1;
  Media.LastBlock=LAB_CAPACITY-1;
  Virtual.Revision=EFI_BLOCK_IO_PROTOCOL_REVISION;
  Virtual.Media=&Media;
  Virtual.Reset=LabReset;
  Virtual.ReadBlocks=LabRead;
  Virtual.WriteBlocks=LabRejectWrite;
  Virtual.FlushBlocks=LabFlush;
  if (LabRead (&Virtual,7,LAB_CAPACITY,512,Proof) != EFI_INVALID_PARAMETER ||
#if A05_VIRTUAL_OVERLAY
      LabRead (&Virtual,7,LAB_CAPACITY-1,1024,Proof) != EFI_INVALID_PARAMETER ||
#else
      LabRead (&Virtual,7,LAB_HEAD-1,1024,Proof) != EFI_INVALID_PARAMETER ||
#endif
      LabRead (&Virtual,7,MAX_UINT64,512,Proof) != EFI_INVALID_PARAMETER ||
      LabRead (&Virtual,7,0,513,Proof) != EFI_BAD_BUFFER_SIZE ||
      LabRead (&Virtual,1,0,512,Proof) != EFI_MEDIA_CHANGED ||
      LabRejectWrite (&Virtual,7,0,512,NULL) != EFI_WRITE_PROTECTED ||
      EFI_ERROR (LabRead (&Virtual,7,LAB_CAPACITY-1,512,Proof)) ||
      CompareMem (Proof, "EFI PART", 8) != 0 ||
      EFI_ERROR (LabRead (&Virtual,7,1,512,Proof)) ||
      CompareMem (Proof, "EFI PART", 8) != 0) {
    return EFI_VOLUME_CORRUPTED;
  }
  Print (L"A05 LAB virtual MSDC PIO CMD8 %u sectors, bounds, RO and both GPT signatures OK\r\n",FakeCard.SectorCount);
  Status=gBS->InstallMultipleProtocolInterfaces (&CardHandle,
         &gEfiDevicePathProtocolGuid,&FakePath,&gEfiBlockIoProtocolGuid,&Virtual,NULL);
  if (!EFI_ERROR (Status)) {
    Status=gBS->ConnectController (CardHandle,NULL,NULL,TRUE);
  }
  if (FakeCard.Failure) {
    Print (L"A05 LAB PIO STOP %a\r\n", FakeCard.Failure);
    Status=EFI_DEVICE_ERROR;
  }
  return Status;
}
VOID
A05ExitPio (VOID)
{
  UINT32 Value;
  UINT32 Index;
  UINTN Shift;
  volatile UINT32 *Uart = (volatile UINT32 *)(UINTN)0x09000000;
#if A05_VIRTUAL_OVERLAY
  CONST CHAR8 *Line="A05 LAB PIO HEX TOTAL CMD17 CMD18 BYTES REJECTS NTFS-SECTORS";
#else
  CONST CHAR8 *Line="A05 LAB PIO HEX TOTAL CMD17 CMD18 BYTES REJECTS";
#endif
  CONST CHAR8 *Digits="0123456789ABCDEF";
  A05CardClose (&FakeCard);
  while (*Line) {
    *Uart=*Line++;
  }
#if A05_VIRTUAL_OVERLAY
  for (Index=0;Index<6;Index++) {
#else
  for (Index=0;Index<5;Index++) {
#endif
    *Uart=' ';
    Value=MmioRead32 (A05_MSDC0_BASE + 0xe0 + Index * 4);
    for (Shift=32;Shift!=0;Shift-=4) {
      *Uart=Digits[(Value >> (Shift-4)) & 15U];
    }
  }
  *Uart='\r';
  *Uart='\n';
  if (A05_MSDC0_BASE == 0x0ba00000U && MmioRead32 (A05_MSDC0_BASE+0xf8) == LAB_TAG &&
      !FakeCard.Failure && !MmioRead32 (A05_MSDC0_BASE+0xf0)) {
    MmioWrite32 (A05_MSDC0_BASE+0xdc, 0x45425331U);
  }
}
