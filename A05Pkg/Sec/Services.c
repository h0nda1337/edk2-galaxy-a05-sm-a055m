// Only the services profile initializes interrupts. Verify the complete
// controller description and timer PPIs before any DXE register accesses.
#include <AArch64/AArch64.h>
#include <Library/ArmLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/FdtLib.h>
#include <Library/PcdLib.h>
#include "Services.h"

STATIC
BOOLEAN
HasString (
  IN CONST VOID   *Fdt,
  IN INT32        Node,
  IN CONST CHAR8  *Property,
  IN CONST CHAR8  *Expected
  )
{
  CONST CHAR8  *Text;
  INT32        Size;

  Text = FdtGetProp (Fdt, Node, Property, &Size);
  return (Text != NULL) && (Size > 0) && (FdtStringListContains (Text, Size, Expected) == 1);
}

STATIC
BOOLEAN
CheckInterruptRanges (
  IN CONST VOID  *Fdt,
  IN INT32       Gic,
  IN BOOLEAN     Lab
  )
{
  CONST UINT32  *Reg;
  INT32         Bytes;

  // The generic MMIO reader rounds to whole pages. Compare the original
  // address cells too, so a shifted or partial register bank cannot pass.
  Reg = FdtGetProp (Fdt, Gic, "reg", &Bytes);
  if ((Reg == NULL) || (Bytes != (Lab ? 8 : 12) * sizeof (UINT32)) ||
      (FdtAddressCells (Fdt, 0) != 2) || (FdtSizeCells (Fdt, 0) != 2) ||
      ((Reg[0] | Reg[2] | Reg[4] | Reg[6]) != 0) ||
      (Fdt32ToCpu (Reg[1]) != FixedPcdGet64 (PcdGicDistributorBase)) ||
      (Fdt32ToCpu (Reg[3]) != (Lab ? 0x10000 : 0x40000)) ||
      (Fdt32ToCpu (Reg[5]) != FixedPcdGet64 (PcdGicRedistributorsBase)) ||
      (Fdt32ToCpu (Reg[7]) != (Lab ? 0xF60000 : 0x200000))) {
    return FALSE;
  }

  return Lab || (((Reg[8] | Reg[10]) == 0) && (Fdt32ToCpu (Reg[9]) == 0x0C53A650) &&
                 (Fdt32ToCpu (Reg[11]) == 0x50));
}

STATIC
BOOLEAN
Enabled (
  IN CONST VOID   *Fdt,
  IN INT32        Node
  )
{
  CONST CHAR8  *Status;
  INT32        Bytes;

  Status = FdtGetProp (Fdt, Node, "status", &Bytes);
  if (Status == NULL) {
    return Bytes == -FDT_ERR_NOTFOUND;
  }

  return ((Bytes == sizeof ("okay")) && (CompareMem (Status, "okay", Bytes) == 0)) ||
         ((Bytes == sizeof ("ok")) && (CompareMem (Status, "ok", Bytes) == 0));
}

BOOLEAN
EFIAPI
A05CheckServices (
  IN CONST VOID               *Fdt,
  IN CONST A05_PLATFORM_MMIO  *Mmio
  )
{
  STATIC CONST UINT32  Ppi[] = { 13, 14, 11, 10, 12 };
  CONST UINT32         *Cells;
  INT32                Gic;
  INT32                Timer;
  INT32                Psci;
  INT32                Bytes;
  UINTN                Index;
  UINTN                Stride;
  UINTN                Count;
  UINTN                VirtualEl;
  CONST CHAR8          *Conduit;
  CONST CHAR8          *Method;

  VirtualEl = FixedPcdGet8 (PcdA05VirtualEl);
  if ((VirtualEl > 2) || ((VirtualEl != 0) && (ArmReadCurrentEL () != (VirtualEl << 2))) ||
      !ArmHasGicSystemRegisters () || (Mmio->GicCount != ((VirtualEl == 0) ? 3 : 2)) ||
      (Mmio->Gic[0].Base != FixedPcdGet64 (PcdGicDistributorBase)) ||
      (Mmio->Gic[1].Base != FixedPcdGet64 (PcdGicRedistributorsBase)) ||
      (Mmio->Gic[0].Size != ((VirtualEl == 0) ? 0x40000 : 0x10000)) ||
      (Mmio->Gic[1].Size != ((VirtualEl == 0) ? 0x200000 : 0xF60000))) {
    return FALSE;
  }

  Gic   = FdtPathOffset (Fdt, "/interrupt-controller");
  Timer = FdtPathOffset (Fdt, "/timer");
  Psci  = FdtPathOffset (Fdt, "/psci");
  Conduit = FixedPcdGetBool (PcdMonitorConduitHvc) ? "hvc" : "smc";
  if ((Gic < 0) || (Timer < 0) || (Psci < 0) ||
      !CheckInterruptRanges (Fdt, Gic, VirtualEl != 0) ||
      !Enabled (Fdt, Timer) || !Enabled (Fdt, Psci) ||
      !HasString (Fdt, Timer, "compatible", "arm,armv8-timer") ||
      (!HasString (Fdt, Psci, "compatible", "arm,psci-1.0") &&
       !HasString (Fdt, Psci, "compatible", "arm,psci-0.2"))) {
    return FALSE;
  }

  Method = FdtGetProp (Fdt, Psci, "method", &Bytes);
  if ((Method == NULL) || (Bytes != sizeof ("smc")) || (CompareMem (Method, Conduit, Bytes) != 0)) {
    return FALSE;
  }

  Stride = (VirtualEl == 0) ? 4 : 3;
  Count  = (VirtualEl == 2) ? 5 : 4;
  Cells = FdtGetProp (Fdt, Gic, "#interrupt-cells", &Bytes);
  if ((Cells == NULL) || (Bytes != sizeof (UINT32)) || (Fdt32ToCpu (*Cells) != Stride)) {
    return FALSE;
  }

  Cells = FdtGetProp (Fdt, Timer, "interrupts", &Bytes);
  if ((Cells == NULL) || (Bytes != Count * Stride * sizeof (UINT32))) {
    return FALSE;
  }

  for (Index = 0; Index < Count; Index++, Cells += Stride) {
    if ((Fdt32ToCpu (Cells[0]) != 1) || (Fdt32ToCpu (Cells[1]) != Ppi[Index]) ||
        (Fdt32ToCpu (Cells[2]) != ((VirtualEl == 0) ? 8 : 4)) ||
        ((Stride == 4) && (Fdt32ToCpu (Cells[3]) != 0))) {
      return FALSE;
    }
  }

  return TRUE;
}
