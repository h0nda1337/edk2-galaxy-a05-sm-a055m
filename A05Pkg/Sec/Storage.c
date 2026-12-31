// Verify MSDC0 against the A05 board description before granting one MMIO
// host page to the eMMC diagnostic. An additional profile also validates
// two read-only clock status pages. Never walk through to the SD host.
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

#ifdef A05_CLOCK_STATUS
STATIC
BOOLEAN
ClockNode (
  IN CONST VOID   *Fdt,
  IN CONST CHAR8  *Path,
  IN CONST CHAR8  *Compatible,
  IN UINTN        Bytes,
  IN UINT32       Base,
  IN UINT32       Handle
  )
{
  CONST UINT32  *Reg;
  INT32         Length;
  INT32         Node;

  Node = FdtPathOffset (Fdt, Path);
  if ((Node < 0) || (Handle == 0) || (Handle == MAX_UINT32) ||
      (FdtNodeOffsetByPhandle (Fdt, Handle) != Node) || (FdtParentOffset (Fdt, Node) != 0) ||
      !Exact (Fdt, Node, "compatible", Compatible, Bytes) || !Cell (Fdt, Node, "#clock-cells", 1)) {
    return FALSE;
  }
  if (((FdtGetProp (Fdt, Node, "status", &Length) != NULL) || (Length != -FDT_ERR_NOTFOUND)) &&
      !Exact (Fdt, Node, "status", "okay", sizeof ("okay"))) {
    return FALSE;
  }
  Reg = FdtGetProp (Fdt, Node, "reg", &Length);
  return (Reg != NULL) && (Length == 4 * sizeof (UINT32)) && ((Reg[0] | Reg[2]) == 0) &&
         (Fdt32ToCpu (Reg[1]) == Base) && (Fdt32ToCpu (Reg[3]) == SIZE_4KB);
}

#ifdef A05_MSDC_PLL
STATIC
BOOLEAN
PllTree (
  IN CONST VOID  *Fdt
  )
{
  STATIC CONST CHAR8  Name[] = "mediatek,apmixed\0syscon";
  INT32               Node;
  INT32               Osc;
  INT32               Length;
  CONST UINT32        *Handle;

  Node = FdtPathOffset (Fdt, "/apmixed@1000c000");
  Osc  = FdtPathOffset (Fdt, "/clocks/clk26m");
  if ((Node < 0) || (Osc < 0) || !DirectBus (Fdt, Node) ||
      !Exact (Fdt, Osc, "compatible", "fixed-clock", sizeof ("fixed-clock")) ||
      (((FdtGetProp (Fdt, Osc, "status", &Length) != NULL) || (Length != -FDT_ERR_NOTFOUND)) &&
       !Exact (Fdt, Osc, "status", "okay", sizeof ("okay"))) ||
      !Cell (Fdt, Osc, "#clock-cells", 0) || !Cell (Fdt, Osc, "clock-frequency", 26000000)) {
    return FALSE;
  }

  Handle = FdtGetProp (Fdt, Node, "phandle", &Length);
  return (Handle != NULL) && (Length == sizeof (*Handle)) &&
         ClockNode (Fdt, "/apmixed@1000c000", Name, sizeof (Name), A05_APMIXED, Fdt32ToCpu (*Handle));
}
#endif

STATIC
BOOLEAN
ClockTree (
  IN CONST VOID  *Fdt,
  IN INT32       Node
  )
{
  STATIC CONST CHAR8  Top[]   = "mediatek,topckgen\0syscon";
  STATIC CONST CHAR8  Infra[] = "mediatek,infracfg_ao\0syscon";
  STATIC CONST CHAR8  Names[] = "source\0hclk\0source_cg\0crypto_clk";
  CONST UINT32        *Clocks;
  INT32               Length;

  Clocks = FdtGetProp (Fdt, Node, "clocks", &Length);
  return (Clocks != NULL) && (Length == 8 * sizeof (UINT32)) &&
         Exact (Fdt, Node, "clock-names", Names, sizeof (Names)) &&
         (Clocks[2] == Clocks[4]) && (Clocks[2] == Clocks[6]) &&
         (Fdt32ToCpu (Clocks[1]) == 60) && (Fdt32ToCpu (Clocks[3]) == 28) &&
         (Fdt32ToCpu (Clocks[5]) == 76) && (Fdt32ToCpu (Clocks[7]) == 68) &&
         ClockNode (Fdt, "/topckgen@10000000", Top, sizeof (Top), A05_TOPCKGEN, Fdt32ToCpu (Clocks[0])) &&
         ClockNode (Fdt, "/infracfg_ao@10001000", Infra, sizeof (Infra), A05_INFRACFG_AO, Fdt32ToCpu (Clocks[2]));
}
#endif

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
#ifdef A05_CLOCK_STATUS
#ifdef A05_MSDC_PLL
    if ((Ranges[Index].Size != 0) && (Start < A05_APMIXED + SIZE_4KB) &&
        ((Start >= A05_APMIXED) || (Ranges[Index].Size > A05_APMIXED - Start))) {
      return TRUE;
    }
#endif
    if (FeaturePcdGet (PcdA05EmmcClock) && (Ranges[Index].Size != 0) &&
        (Start < A05_TOPCKGEN + A05_CLOCK_PAGES) &&
        ((Start >= A05_TOPCKGEN) || (Ranges[Index].Size > A05_TOPCKGEN - Start))) {
      return TRUE;
    }
#endif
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
#ifdef A05_CLOCK_STATUS
#ifdef A05_MSDC_PLL
      !FeaturePcdGet (PcdA05EmmcClock) || !PllTree (Fdt) ||
#endif
      (FeaturePcdGet (PcdA05EmmcClock) && !ClockTree (Fdt, Node)) ||
#endif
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
