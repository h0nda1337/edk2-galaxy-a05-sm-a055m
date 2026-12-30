// The stock ramdisk came from LK at a recorded physical address. A separate
// QEMU loader places an unmodified decompressed kernel in a lab-only slot.
#include <PiPei.h>
#include <A05RamBoot.h>
#include <Library/BaseMemoryLib.h>
#include <Library/FdtLib.h>
#include "LabLinux.h"

STATIC
BOOLEAN
Exclusive (
  IN CONST A05_MEMORY_LAYOUT  *Layout,
  IN UINT64                   Base,
  IN UINT64                   Size
  )
{
  UINTN                   Index;
  UINTN                   Owners;
  UINTN                   Banks;
  CONST A05_MEMORY_RANGE  *Range;
  UINT64                  End;

  End    = Base + ALIGN_VALUE (Size, EFI_PAGE_SIZE);
  Owners = 0;
  Banks  = 0;
  for (Index = 0; Index < Layout->BankCount; Index++) {
    Range = &Layout->Banks[Index];
    if ((Range->Base <= Base) && (Range->Size >= End - Range->Base)) {
      Banks++;
    }
  }

  for (Index = 0; Index < Layout->ExcludedCount; Index++) {
    Range = &Layout->Excluded[Index];
    if ((Range->Base < End) &&
        ((Range->Base >= Base) || (Range->Size > Base - Range->Base))) {
      if ((Range->Base != Base) || (Range->Size != Size)) {
        return FALSE;
      }

      Owners++;
    }
  }

  return (Owners == 1) && (Banks == 1);
}

BOOLEAN
A05ValidateRamBoot (
  IN CONST VOID               *Fdt,
  IN CONST A05_MEMORY_LAYOUT  *Layout
  )
{
  CONST UINT32  *Reg;
  CONST UINT32  *Start;
  CONST UINT32  *End;
  CONST UINT8   *Kernel;
  CONST UINT8   *Initrd;
  INT32         Chosen;
  INT32         Node;
  INT32         Length;

  Chosen = FdtPathOffset (Fdt, "/chosen");
  Node   = FdtPathOffset (Fdt, "/reserved-memory/a05-qemu-kernel");
  if ((Node < 0) || (Chosen < 0) ||
      (FdtGetProp (Fdt, Node, "a05,ramboot-test", &Length) == NULL) || (Length != 0) ||
      (FdtGetProp (Fdt, Node, "no-map", NULL) != NULL) ||
      (FdtGetProp (Fdt, Node, "reusable", NULL) != NULL) ||
      (FdtGetProp (Fdt, Node, "status", NULL) != NULL)) {
    return FALSE;
  }

  Reg = FdtGetProp (Fdt, Node, "reg", &Length);
  if ((Reg == NULL) || (Length != 4 * sizeof (*Reg)) || ((Reg[0] | Reg[2]) != 0) ||
      (Fdt32ToCpu (Reg[1]) != A05_RAM_KERNEL_BASE) ||
      (Fdt32ToCpu (Reg[3]) != A05_RAM_KERNEL_SIZE)) {
    return FALSE;
  }

  Start = FdtGetProp (Fdt, Chosen, "linux,initrd-start", &Length);
  if ((Start == NULL) || (Length != sizeof (*Start)) || (Fdt32ToCpu (*Start) != A05_LK_INITRD_BASE)) {
    return FALSE;
  }

  End = FdtGetProp (Fdt, Chosen, "linux,initrd-end", &Length);
  if ((End == NULL) || (Length != sizeof (*End)) ||
      (Fdt32ToCpu (*End) != A05_LK_INITRD_BASE + A05_LK_INITRD_SIZE) ||
      !Exclusive (Layout, A05_RAM_KERNEL_BASE, A05_RAM_KERNEL_SIZE) ||
      !Exclusive (Layout, A05_LK_INITRD_BASE, A05_LK_INITRD_SIZE)) {
    return FALSE;
  }

  // Host-side hashes pin the complete input. Here catch an absent or swapped
  // QEMU loader before mapping the two sources. LoadImage checks the PE.
  Kernel = (CONST UINT8 *)(UINTN)A05_RAM_KERNEL_BASE;
  Initrd = (CONST UINT8 *)(UINTN)A05_LK_INITRD_BASE;
  return (CompareMem (Kernel, "MZ", 2) == 0) &&
         (CompareMem (Kernel + 56, "ARM\x64\x40\0\0\0", 8) == 0) &&
         (CompareMem (Kernel + 64, "PE\0\0\x64\xaa", 6) == 0) &&
         (CompareMem (Initrd, "\x02\x21\x4c\x18", 4) == 0);
}
