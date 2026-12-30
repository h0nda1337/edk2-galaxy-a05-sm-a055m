// The LK reconstruction describes the incoming handoff. The OS needs the
// virtual machine's own tree, placed by QEMU at the start of guest RAM.
#include <PiPei.h>
#include <A05LabLogs.h>
#include <Guid/FdtHob.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/FdtLib.h>
#include <Library/HobLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/PcdLib.h>
#include "LabLinux.h"

#define MODEL_DTB  ((CONST VOID *)(UINTN)0x40000000)

STATIC
BOOLEAN
IsString (
  IN CONST VOID   *Fdt,
  IN INT32        Node,
  IN CONST CHAR8  *Key,
  IN CONST CHAR8  *Expected
  )
{
  CONST CHAR8  *Value;
  INT32        Length;

  Value = FdtGetProp (Fdt, Node, Key, &Length);
  return (Value != NULL) && (Length == (INT32)AsciiStrSize (Expected)) &&
         (CompareMem (Value, Expected, Length) == 0);
}

STATIC
BOOLEAN
CheckLogs (
  IN CONST VOID               *Fdt,
  IN CONST A05_MEMORY_LAYOUT  *Layout
  )
{
  CONST A05_MEMORY_RANGE  *Range;
  CONST UINT32            *Reg;
  INT32                   Parent;
  INT32                   Node;
  INT32                   Length;
  UINTN                   Index;
  UINTN                   Other;
  UINTN                   Count;
  UINT64                  Base;
  UINT64                  Size;

  Parent = FdtPathOffset (Fdt, "/reserved-memory");
  if ((Parent < 0) || (FdtAddressCells (Fdt, Parent) != 2) ||
      (FdtSizeCells (Fdt, Parent) != 2) ||
      (FdtGetProp (Fdt, Parent, "ranges", &Length) == NULL) || (Length != 0)) {
    return FALSE;
  }

  if (Fdt == MODEL_DTB) {
    Node = FdtPathOffset (Fdt, "/sec_debug");
    if ((Node < 0) || !IsString (Fdt, Node, "compatible", "samsung,sec_debug") ||
        !IsString (Fdt, Node, "status", "okay") ||
        (FdtGetProp (Fdt, Node, "reg", NULL) != NULL)) {
      return FALSE;
    }

    Count = 0;
    for (Node = FdtFirstSubnode (Fdt, Parent); Node >= 0; Node = FdtNextSubnode (Fdt, Node)) {
      Count++;
    }

    if ((Node != -FDT_ERR_NOTFOUND) || (Count != ARRAY_SIZE (mA05Logs))) {
      return FALSE;
    }
  }

  for (Index = 0; Index < ARRAY_SIZE (mA05Logs); Index++) {
    Base = mA05Logs[Index].Base;
    Size = mA05Logs[Index].Size;
    Node = FdtSubnodeOffset (Fdt, Parent, mA05Logs[Index].Compatible + sizeof ("samsung,") - 1);
    if ((Node < 0) || (FdtGetProp (Fdt, Node, "no-map", NULL) != NULL) ||
        (FdtGetProp (Fdt, Node, "reusable", NULL) != NULL) ||
        (FdtGetProp (Fdt, Node, "status", NULL) != NULL) ||
        ((Fdt == MODEL_DTB) && !IsString (Fdt, Node, "compatible", mA05Logs[Index].Compatible))) {
      return FALSE;
    }

    Reg = FdtGetProp (Fdt, Node, "reg", &Length);
    if ((Reg == NULL) || (Length != 4 * sizeof (UINT32)) || ((Reg[0] | Reg[2]) != 0) ||
        (Fdt32ToCpu (Reg[1]) != Base) || (Fdt32ToCpu (Reg[3]) != Size)) {
      return FALSE;
    }

    if (Fdt == MODEL_DTB) {
      continue;
    }

    Count = 0;
    for (Other = 0; Other < Layout->ExcludedCount; Other++) {
      Range = &Layout->Excluded[Other];
      if ((Range->Base < Base + Size) &&
          ((Range->Base >= Base) || (Range->Size > Base - Range->Base))) {
        if ((Range->Base != Base) || (Range->Size != Size)) {
          return FALSE;
        }

        Count++;
      }
    }

    if (Count != 1) {
      return FALSE;
    }
  }

  return TRUE;
}

STATIC
BOOLEAN
CheckDevice (
  IN CONST CHAR8  *Name,
  IN UINT32       Base,
  IN UINT32       Size
  )
{
  INT32         Node;
  INT32         Length;
  CONST UINT32  *Reg;

  Node = FdtNodeOffsetByCompatible (MODEL_DTB, -1, Name);
  if ((Node < 0) || (FdtParentOffset (MODEL_DTB, Node) != 0) ||
      (FdtNodeOffsetByCompatible (MODEL_DTB, Node, Name) >= 0)) {
    return FALSE;
  }

  Reg = FdtGetProp (MODEL_DTB, Node, "reg", &Length);
  return (Reg != NULL) && (Length == 4 * sizeof (UINT32)) && ((Reg[0] | Reg[2]) == 0) &&
         (Fdt32ToCpu (Reg[1]) == Base) && (Fdt32ToCpu (Reg[3]) == Size);
}

BOOLEAN
A05ValidateVirtualDtb (
  IN UINT64                   Fd,
  IN CONST VOID               *Fdt,
  IN CONST A05_MEMORY_LAYOUT  *Layout
  )
{
  INT32         Bytes;
  CONST UINT32  *Reg;
  INT32         Node;

  if ((Fd != 0x40080000) || ((UINTN)Fdt != 0x4bc80000) ||
      !CheckLogs (Fdt, Layout) || (FdtCheckHeader (MODEL_DTB) != 0) ||
      (FdtTotalSize (MODEL_DTB) > SIZE_512KB) ||
      (FdtAddressCells (MODEL_DTB, 0) != 2) || (FdtSizeCells (MODEL_DTB, 0) != 2)) {
    return FALSE;
  }

  if (!IsString (MODEL_DTB, 0, "compatible", "linux,dummy-virt") ||
      !CheckLogs (MODEL_DTB, Layout)) {
    return FALSE;
  }

  Node = FdtNodeOffsetByCompatible (MODEL_DTB, -1, "arm,gic-v3");
  if ((Node < 0) || (FdtParentOffset (MODEL_DTB, Node) != 0) ||
      (FdtNodeOffsetByCompatible (MODEL_DTB, Node, "arm,gic-v3") >= 0)) {
    return FALSE;
  }

  Reg = FdtGetProp (MODEL_DTB, Node, "reg", &Bytes);
  return (Reg != NULL) && (Bytes == 8 * sizeof (UINT32)) &&
         ((Reg[0] | Reg[2] | Reg[4] | Reg[6]) == 0) &&
         (Fdt32ToCpu (Reg[1]) == 0x0c000000) && (Fdt32ToCpu (Reg[3]) == 0x40000) &&
         (Fdt32ToCpu (Reg[5]) == 0x0c040000) && (Fdt32ToCpu (Reg[7]) == 0x200000) &&
         CheckDevice ("arm,pl011", 0x09000000, SIZE_4KB) &&
         (FeaturePcdGet (PcdA05LabRamBoot)
          ? ((FdtNodeOffsetByCompatible (MODEL_DTB, -1, "qemu,fw-cfg-mmio") == -FDT_ERR_NOTFOUND) &&
             A05ValidateRamBoot (Fdt, Layout))
          : CheckDevice ("qemu,fw-cfg-mmio", 0x09020000, 0x18));
}

BOOLEAN
A05PublishVirtualDtb (
  VOID
  )
{
  EFI_PEI_HOB_POINTERS  Hob;
  UINTN                 Size;
  UINTN                 Index;
  UINT64                Copy;

  // DTSpec 3.5.4: mark mapped reservations as allocated BootServicesData.
  // Linux needs the linear RAM mapping and still reserves the buffers via
  // its own DTB. Only convert whole, previously excluded resource HOBs.
  for (Index = 0; Index < ARRAY_SIZE (mA05Logs); Index++) {
    for (Hob.Raw = GetHobList (); !END_OF_HOB_LIST (Hob); Hob.Raw = GET_NEXT_HOB (Hob)) {
      if ((GET_HOB_TYPE (Hob) == EFI_HOB_TYPE_RESOURCE_DESCRIPTOR) &&
          (Hob.ResourceDescriptor->ResourceType == EFI_RESOURCE_MEMORY_RESERVED) &&
          (Hob.ResourceDescriptor->PhysicalStart == mA05Logs[Index].Base) &&
          (Hob.ResourceDescriptor->ResourceLength == mA05Logs[Index].Size)) {
        break;
      }
    }

    if (END_OF_HOB_LIST (Hob)) {
      return FALSE;
    }

    Hob.ResourceDescriptor->ResourceType       = EFI_RESOURCE_SYSTEM_MEMORY;
    Hob.ResourceDescriptor->ResourceAttribute |= EFI_RESOURCE_ATTRIBUTE_WRITE_BACK_CACHEABLE |
                                                EFI_RESOURCE_ATTRIBUTE_TESTED;
    BuildMemoryAllocationHob (mA05Logs[Index].Base, mA05Logs[Index].Size, EfiBootServicesData);
  }

  Size = FdtTotalSize (MODEL_DTB);
  Copy = (UINTN)AllocatePages (EFI_SIZE_TO_PAGES (Size));
  if (Copy == 0) {
    return FALSE;
  }

  CopyMem ((VOID *)(UINTN)Copy, MODEL_DTB, Size);
  return BuildGuidDataHob (&gFdtHobGuid, &Copy, sizeof (Copy)) != NULL;
}
