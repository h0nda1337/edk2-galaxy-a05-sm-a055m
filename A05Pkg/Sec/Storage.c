// Verify MSDC0 against the A05 board description before granting one MMIO
// page to the separate eMMC diagnostic. Never walk through to the SD host.
#include <PiPei.h>
#include <A05Storage.h>
#include <Library/BaseMemoryLib.h>
#include <Library/FdtLib.h>
#include <Library/PcdLib.h>
#include "Services.h"

STATIC
BOOLEAN
Exact (
  IN CONST VOID   *Fdt,
  IN INT32        Node,
  IN CONST CHAR8  *Name,
  IN CONST VOID   *Expected OPTIONAL,
  IN UINTN        Bytes
  )
{
  CONST VOID  *Value;
  INT32       Length;

  Value = FdtGetProp (Fdt, Node, Name, &Length);
  return (Value != NULL) && (Length == (INT32)Bytes) &&
         ((Bytes == 0) || (CompareMem (Value, Expected, Bytes) == 0));
}

STATIC
BOOLEAN
Cell (
  IN CONST VOID   *Fdt,
  IN INT32        Node,
  IN CONST CHAR8  *Name,
  IN UINT32       Expected
  )
{
  UINT32  Value;

  Value = Fdt32ToCpu (Expected);
  return Exact (Fdt, Node, Name, &Value, sizeof (Value));
}

STATIC
BOOLEAN
DirectBus (
  IN CONST VOID  *Fdt,
  IN INT32       Node
  )
{
  STATIC CONST CHAR8  Properties[][24] = {
    "iommus", "iommu-map", "dma-ranges", "dma-coherent", "restricted-dma-pool",
    "memory-region", "dma-parent", "dma-mem", "msi-map"
  };
  INT32  Length;
  UINTN  Index;

  // The diagnostic has no DMA translation or remapping driver. Reject
  // anything except the direct child of / on this exact board description.
  if (FdtParentOffset (Fdt, Node) != 0) {
    return FALSE;
  }
  for (Index = 0; Index < ARRAY_SIZE (Properties); Index++) {
    if ((FdtGetProp (Fdt, Node, Properties[Index], &Length) != NULL) || (Length != -FDT_ERR_NOTFOUND) ||
        (FdtGetProp (Fdt, 0, Properties[Index], &Length) != NULL) || (Length != -FDT_ERR_NOTFOUND)) {
      return FALSE;
    }
  }
  return TRUE;
}

STATIC
BOOLEAN
Clashes (
  IN CONST A05_MEMORY_RANGE  *Ranges,
  IN UINTN                   Count
  )
{
  UINTN  Index;
  UINT64 Start;

  for (Index = 0; Index < Count; Index++) {
    Start = Ranges[Index].Base;
    if ((Ranges[Index].Size != 0) && (Start < A05_MSDC0_BASE + A05_MSDC0_SIZE) &&
        ((Start >= A05_MSDC0_BASE) || (Ranges[Index].Size > A05_MSDC0_BASE - Start))) {
      return TRUE;
    }
  }

  return FALSE;
}

BOOLEAN
EFIAPI
A05CheckStorage (
  IN CONST VOID               *Fdt,
  IN CONST A05_PLATFORM_MMIO  *Mmio,
  IN CONST A05_MEMORY_LAYOUT  *Layout
  )
{
  CONST UINT32  *Reg;
  INT32         Node;
  INT32         Length;
  UINTN         Index;

  Node = FdtPathOffset (Fdt, "/mmc@11230000");
  if ((Node < 0) || (FdtAddressCells (Fdt, 0) != 2) || (FdtSizeCells (Fdt, 0) != 2) ||
      (FeaturePcdGet (PcdA05EmmcDma) && !DirectBus (Fdt, Node)) ||
      !Exact (Fdt, Node, "compatible", "mediatek,mt6768-mmc", sizeof ("mediatek,mt6768-mmc")) ||
      !Exact (Fdt, Node, "status", "okay", sizeof ("okay")) ||
      !Exact (Fdt, Node, "non-removable", NULL, 0) ||
      !Exact (Fdt, Node, "no-sd", NULL, 0) || !Exact (Fdt, Node, "no-sdio", NULL, 0) ||
      !Cell (Fdt, Node, "host-index", 0) || !Cell (Fdt, Node, "bus-width", 8) ||
      !Cell (Fdt, Node, "max-frequency", 200000000) ||
      (FdtGetProp (Fdt, Node, "no-mmc", &Length) != NULL) || (Length != -FDT_ERR_NOTFOUND)) {
    return FALSE;
  }

  Reg = FdtGetProp (Fdt, Node, "reg", &Length);
  if ((Reg == NULL) || (Length != 8 * sizeof (UINT32)) ||
      ((Reg[0] | Reg[2] | Reg[4] | Reg[6]) != 0) ||
      (Fdt32ToCpu (Reg[1]) != A05_MSDC0_BASE) || (Fdt32ToCpu (Reg[3]) != A05_MSDC0_SIZE) ||
      (Fdt32ToCpu (Reg[5]) != A05_MSDC0_TOP) || (Fdt32ToCpu (Reg[7]) != SIZE_4KB)) {
    return FALSE;
  }

  for (Index = 0; Index < ARRAY_SIZE (Mmio->Uart); Index++) {
    if (Mmio->UartPresent[Index] && Clashes (&Mmio->Uart[Index], 1)) {
      return FALSE;
    }
  }

  return !Clashes (Mmio->Gic, Mmio->GicCount) && !Clashes (Layout->Banks, Layout->BankCount) &&
         !Clashes (Layout->Excluded, Layout->ExcludedCount);
}
