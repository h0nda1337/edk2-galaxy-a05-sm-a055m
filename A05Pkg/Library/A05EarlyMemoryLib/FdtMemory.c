#include <Library/A05EarlyMemoryLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/FdtLib.h>

#define A05_MAX_DTB_SIZE      (2U * 1024U * 1024U)

STATIC
UINT64
ReadCells (
  IN CONST UINT32  *Cells,
  IN INT32         Count
  )
{
  UINT64  Value;

  Value = Fdt32ToCpu (Cells[0]);
  if (Count == 2) {
    Value = (Value << 32) | Fdt32ToCpu (Cells[1]);
  }

  return Value;
}

STATIC
RETURN_STATUS
ReadRanges (
  IN CONST VOID          *Fdt,
  IN INT32               Parent,
  IN INT32               Node,
  IN OUT A05_MEMORY_RANGE *Ranges,
  IN OUT UINTN           *Count,
  IN UINTN               Capacity
  )
{
  CONST UINT32  *Cells;
  INT32         AddressCells;
  INT32         SizeCells;
  INT32         Length;
  INT32         TupleBytes;
  UINT64        Size;

  Cells = FdtGetProp (Fdt, Node, "reg", &Length);
  if (Cells == NULL) {
    return (Length == -FDT_ERR_NOTFOUND) ? RETURN_NOT_FOUND : RETURN_COMPROMISED_DATA;
  }

  AddressCells = FdtAddressCells (Fdt, Parent);
  SizeCells    = FdtSizeCells (Fdt, Parent);
  if ((AddressCells < 1) || (AddressCells > 2) || (SizeCells < 1) || (SizeCells > 2)) {
    return RETURN_UNSUPPORTED;
  }

  TupleBytes = (AddressCells + SizeCells) * sizeof (UINT32);
  if ((Length == 0) || ((Length % TupleBytes) != 0)) {
    return RETURN_COMPROMISED_DATA;
  }

  for (; Length > 0; Length -= TupleBytes, Cells += AddressCells + SizeCells) {
    Size = ReadCells (Cells + AddressCells, SizeCells);
    if (Size == 0) {
      continue;
    }

    if (*Count >= Capacity) {
      return RETURN_OUT_OF_RESOURCES;
    }

    Ranges[*Count].Base = ReadCells (Cells, AddressCells);
    Ranges[*Count].Size = Size;
    (*Count)++;
  }

  return RETURN_SUCCESS;
}

STATIC
BOOLEAN
NodeIsEnabled (
  IN CONST VOID  *Fdt,
  IN INT32       Node
  )
{
  CONST CHAR8  *Status;
  INT32        Length;

  Status = FdtGetProp (Fdt, Node, "status", &Length);
  if (Status == NULL) {
    return Length == -FDT_ERR_NOTFOUND;
  }

  return ((Length == sizeof ("okay")) && (CompareMem (Status, "okay", sizeof ("okay")) == 0)) ||
         ((Length == sizeof ("ok")) && (CompareMem (Status, "ok", sizeof ("ok")) == 0));
}

// Only the surface observed in LK on the SM-A055M is supported so far.
// A constant alone never authorizes a write.
#define A05_LK_FB_BASE      0x75E50000ULL
#define A05_LK_FB_SIZE      0x00FB0000ULL
#define A05_LK_FB_TAG_SIZE  60

STATIC
BOOLEAN
MatchesDisplayTag (
  IN CONST VOID  *Fdt,
  IN INT32       Chosen
  )
{
  STATIC CONST CHAR8 *CONST Names[] = {
    "atag,videolfb-fb_base_h", "atag,videolfb-fb_base_l",
    "atag,videolfb-vramSize", "atag,videolfb-islcm_inited",
    "atag,videolfb-islcmfound"
  };
  CONST UINT32  *Cells;
  UINT32        Values[ARRAY_SIZE (Names)];
  INT32         Length;
  UINTN         Index;

  // The A05 vendor display module consumes one native little-endian LK
  // structure. Read it as aligned 32-bit words, never as a UINT64 pointer.
  // The pre-overlay split properties may still describe another panel.
  Cells = FdtGetProp (Fdt, Chosen, "atag,videolfb", &Length);
  if (Cells != NULL) {
    return (Length == A05_LK_FB_TAG_SIZE) &&
           (Cells[0] == A05_LK_FB_BASE) && (Cells[1] == 0) &&
           (Cells[2] == 1) && (Cells[4] == A05_LK_FB_SIZE);
  }

  // Malformed or contradictory native data must not enable the fallback.
  if (Length != -FDT_ERR_NOTFOUND) {
    return FALSE;
  }

  for (Index = 0; Index < ARRAY_SIZE (Names); Index++) {
    Cells = FdtGetProp (Fdt, Chosen, Names[Index], &Length);
    if ((Cells == NULL) || (Length != sizeof (UINT32))) {
      return FALSE;
    }

    Values[Index] = Fdt32ToCpu (*Cells);
  }

  return (Values[0] == 0) && (Values[1] == A05_LK_FB_BASE) &&
         (Values[2] == A05_LK_FB_SIZE) && (Values[3] == 1) && (Values[4] == 1);
}

BOOLEAN
EFIAPI
A05ReadFramebuffer (
  IN CONST VOID               *Fdt,
  IN CONST A05_MEMORY_LAYOUT  *Layout,
  OUT A05_MEMORY_RANGE        *Framebuffer
  )
{
  CONST CHAR8             *Compatible;
  CONST UINT32            *Cells;
  CONST A05_MEMORY_RANGE  *Range;
  INT32                   Chosen;
  INT32                   Parent;
  INT32                   Node;
  INT32                   Length;
  UINTN                   Index;
  UINTN                   Matches;

  if ((Fdt == NULL) || (Layout == NULL) || (Framebuffer == NULL) ||
      (Layout->ExcludedCount > A05_MAX_EXCLUSIONS) || (FdtCheckHeader (Fdt) != 0)) {
    return FALSE;
  }

  Compatible = FdtGetProp (Fdt, 0, "compatible", &Length);
  if ((Compatible == NULL) || (Length <= 0) ||
      (FdtStringListContains (Compatible, Length, "mediatek,MT6768") != 1)) {
    return FALSE;
  }

  Chosen = FdtPathOffset (Fdt, "/chosen");
  Parent = FdtPathOffset (Fdt, "/reserved-memory");
  Node   = FdtPathOffset (Fdt, "/reserved-memory/mblock-16-framebuffer");
  if ((Chosen < 0) || (Parent < 0) || (Node < 0) ||
      !NodeIsEnabled (Fdt, Parent) || !NodeIsEnabled (Fdt, Node) ||
      (FdtAddressCells (Fdt, Parent) != 2) || (FdtSizeCells (Fdt, Parent) != 2) ||
      (FdtGetProp (Fdt, Parent, "ranges", &Length) == NULL) || (Length != 0) ||
      (FdtGetProp (Fdt, Node, "no-map", &Length) == NULL) || (Length != 0) ||
      (FdtGetProp (Fdt, Node, "reusable", &Length) != NULL) || (Length != -FDT_ERR_NOTFOUND) ||
      !MatchesDisplayTag (Fdt, Chosen)) {
    return FALSE;
  }

  Cells = FdtGetProp (Fdt, Node, "reg", &Length);
  if ((Cells == NULL) || (Length != 4 * sizeof (UINT32)) ||
      (ReadCells (Cells, 2) != A05_LK_FB_BASE) ||
      (ReadCells (Cells + 2, 2) != A05_LK_FB_SIZE)) {
    return FALSE;
  }

  // Require exactly one owner. An overlapping initrd, firmware, DTB or
  // another reservation invalidates the whole display, even outside /memory.
  Matches = 0;
  for (Index = 0; Index < Layout->ExcludedCount; Index++) {
    Range = &Layout->Excluded[Index];
    if ((Range->Size == 0) || (Range->Base > MAX_UINT64 - Range->Size)) {
      return FALSE;
    }

    if ((Range->Base < A05_LK_FB_BASE + A05_LK_FB_SIZE) &&
        (A05_LK_FB_BASE < Range->Base + Range->Size)) {
      if ((Range->Base != A05_LK_FB_BASE) || (Range->Size != A05_LK_FB_SIZE)) {
        return FALSE;
      }

      Matches++;
    }
  }

  if (Matches != 1) {
    return FALSE;
  }

  Framebuffer->Base = A05_LK_FB_BASE;
  Framebuffer->Size = A05_LK_FB_SIZE;
  return TRUE;
}

STATIC
BOOLEAN
IsEmptyZoneMovablePool (
  IN CONST VOID  *Fdt,
  IN INT32       Node
  )
{
  STATIC CONST CHAR8  PoolName[] = "zone-movable-cma-memory";
  CONST CHAR8         *Name;
  INT32               Length;
  INT32               Property;

  // On the A05 this placeholder may be present without a memory request.
  if ((FdtPathOffset (Fdt, "/reserved-memory/zone-movable-cma-memory") != Node) ||
      (FdtFirstSubnode (Fdt, Node) != -FDT_ERR_NOTFOUND)) {
    return FALSE;
  }

  Property = FdtFirstPropertyOffset (Fdt, Node);
  if (Property == -FDT_ERR_NOTFOUND) {
    return TRUE;
  }

  Name = FdtGetProp (Fdt, Node, "name", &Length);
  return (Property >= 0) && (Name != NULL) && (Length == sizeof (PoolName)) &&
         (CompareMem (Name, PoolName, sizeof (PoolName)) == 0) &&
         (FdtNextPropertyOffset (Fdt, Property) == -FDT_ERR_NOTFOUND);
}

STATIC
BOOLEAN
IsDeferredA05Pool (
  IN CONST VOID  *Fdt,
  IN INT32       Node
  )
{
  STATIC CONST CHAR8 *CONST Paths[] = {
    "/reserved-memory/reserve-memory-sspm_share",
    "/reserved-memory/reserve-memory-scp_share",
    "/reserved-memory/ion-carveout-heap",
    "/reserved-memory/consys-reserve-memory",
    "/reserved-memory/wifi-reserve-memory"
  };
  CONST CHAR8  *Compatible;
  INT32        Bytes;
  UINTN        Index;

  // These size-only requests have no physical allocation in the handoff.
  // Keep static reg entries and the FDT reservation map authoritative.
  Compatible = FdtGetProp (Fdt, 0, "compatible", &Bytes);
  if ((Compatible == NULL) || (Bytes <= 0) ||
      (FdtStringListContains (Compatible, Bytes, "mediatek,MT6768") != 1)) {
    return FALSE;
  }

  for (Index = 0; Index < ARRAY_SIZE (Paths); Index++) {
    if (FdtPathOffset (Fdt, Paths[Index]) == Node) {
      return TRUE;
    }
  }

  return FALSE;
}

STATIC
RETURN_STATUS
ReadInitrd (
  IN CONST VOID          *Fdt,
  OUT A05_MEMORY_RANGE  *Range
  )
{
  CONST UINT32  *Start;
  CONST UINT32  *End;
  INT32         Node;
  INT32         StartBytes;
  INT32         EndBytes;
  UINT64        EndAddress;

  Node = FdtPathOffset (Fdt, "/chosen");
  if (Node < 0) {
    return (Node == -FDT_ERR_NOTFOUND) ? RETURN_NOT_FOUND : RETURN_COMPROMISED_DATA;
  }

  Start = FdtGetProp (Fdt, Node, "linux,initrd-start", &StartBytes);
  End   = FdtGetProp (Fdt, Node, "linux,initrd-end", &EndBytes);
  if ((Start == NULL) && (End == NULL) &&
      (StartBytes == -FDT_ERR_NOTFOUND) && (EndBytes == -FDT_ERR_NOTFOUND)) {
    return RETURN_NOT_FOUND;
  }

  if ((Start == NULL) || (End == NULL) ||
      ((StartBytes != 4) && (StartBytes != 8)) ||
      ((EndBytes != 4) && (EndBytes != 8))) {
    return RETURN_COMPROMISED_DATA;
  }

  Range->Base = ReadCells (Start, StartBytes / 4);
  EndAddress  = ReadCells (End, EndBytes / 4);
  if (EndAddress <= Range->Base) {
    return RETURN_COMPROMISED_DATA;
  }

  Range->Size = EndAddress - Range->Base;
  return RETURN_SUCCESS;
}

RETURN_STATUS
EFIAPI
A05ReadMemoryLayout (
  IN CONST VOID              *Fdt,
  IN CONST A05_MEMORY_RANGE  *Image,
  OUT A05_MEMORY_LAYOUT      *Layout
  )
{
  A05_MEMORY_RANGE  *Banks;
  A05_MEMORY_RANGE  *Excluded;
  UINTN             BankCount;
  UINTN             ExcludedCount;
  INT32             Node;
  INT32             Reserved;
  INT32             Length;
  INTN              Index;
  INTN              Entries;
  CONST CHAR8       *Type;
  RETURN_STATUS     Status;

  if ((Fdt == NULL) || (Image == NULL) || (Layout == NULL)) {
    return RETURN_INVALID_PARAMETER;
  }

  if ((FdtCheckHeader (Fdt) != 0) || (FdtTotalSize (Fdt) > A05_MAX_DTB_SIZE)) {
    return RETURN_COMPROMISED_DATA;
  }

  Banks     = Layout->Banks;
  Excluded  = Layout->Excluded;
  BankCount = 0;
  for (Node = FdtFirstSubnode (Fdt, 0); Node >= 0; Node = FdtNextSubnode (Fdt, Node)) {
    Type = FdtGetProp (Fdt, Node, "device_type", &Length);
    if ((Type == NULL) || (Length != sizeof ("memory")) ||
        (CompareMem (Type, "memory", sizeof ("memory")) != 0) || !NodeIsEnabled (Fdt, Node)) {
      continue;
    }

    Status = ReadRanges (Fdt, 0, Node, Banks, &BankCount, A05_MAX_RAM_BANKS);
    if (RETURN_ERROR (Status)) {
      return Status;
    }
  }

  if ((Node != -FDT_ERR_NOTFOUND) || (BankCount == 0)) {
    return RETURN_COMPROMISED_DATA;
  }

  Excluded[0] = *Image;
  Excluded[1].Base = (UINTN)Fdt;
  Excluded[1].Size = FdtTotalSize (Fdt);
  ExcludedCount = 2;
  Entries = FdtGetNumberOfReserveMapEntries (Fdt);
  if ((Entries < 0) || (Entries > A05_MAX_EXCLUSIONS - 3)) {
    return RETURN_COMPROMISED_DATA;
  }

  for (Index = 0; Index < Entries; Index++) {
    if (FdtGetReserveMapEntry (Fdt, Index, &Excluded[ExcludedCount].Base,
                              &Excluded[ExcludedCount].Size) != 0) {
      return RETURN_COMPROMISED_DATA;
    }

    if (Excluded[ExcludedCount].Size != 0) {
      ExcludedCount++;
    }
  }

  Reserved = FdtPathOffset (Fdt, "/reserved-memory");
  if (Reserved >= 0) {
    if ((FdtGetProp (Fdt, Reserved, "ranges", &Length) == NULL) || (Length != 0)) {
      return RETURN_UNSUPPORTED;
    }

    for (Node = FdtFirstSubnode (Fdt, Reserved); Node >= 0; Node = FdtNextSubnode (Fdt, Node)) {
      if (!NodeIsEnabled (Fdt, Node)) {
        continue;
      }

      Status = ReadRanges (Fdt, Reserved, Node, Excluded, &ExcludedCount, A05_MAX_EXCLUSIONS - 1);
      if ((Status == RETURN_NOT_FOUND) &&
          (FdtGetProp (Fdt, Node, "size", NULL) != NULL) &&
          (((FdtGetProp (Fdt, Node, "reusable", NULL) != NULL) &&
            (FdtGetProp (Fdt, Node, "no-map", NULL) == NULL)) ||
           IsDeferredA05Pool (Fdt, Node))) {
        continue;
      }

      if ((Status == RETURN_NOT_FOUND) && IsEmptyZoneMovablePool (Fdt, Node)) {
        continue;
      }

      if (RETURN_ERROR (Status)) {
        return Status;
      }
    }

    if (Node != -FDT_ERR_NOTFOUND) {
      return RETURN_COMPROMISED_DATA;
    }
  } else if (Reserved != -FDT_ERR_NOTFOUND) {
    return RETURN_COMPROMISED_DATA;
  }

  Status = ReadInitrd (Fdt, &Excluded[ExcludedCount]);
  if (Status == RETURN_SUCCESS) {
    ExcludedCount++;
  } else if (Status != RETURN_NOT_FOUND) {
    return Status;
  }

  Layout->BankCount     = BankCount;
  Layout->ExcludedCount = ExcludedCount;
  return RETURN_SUCCESS;
}

RETURN_STATUS
EFIAPI
A05SelectEarlyMemoryFromFdt (
  IN CONST VOID              *Fdt,
  IN CONST A05_MEMORY_RANGE  *Image,
  IN UINT64                   Size,
  OUT A05_MEMORY_RANGE       *Selected
  )
{
  A05_MEMORY_LAYOUT  Layout;
  RETURN_STATUS      Status;

  Status = A05ReadMemoryLayout (Fdt, Image, &Layout);
  if (RETURN_ERROR (Status)) {
    return Status;
  }

  return A05SelectEarlyMemory (Layout.Banks, Layout.BankCount, Layout.Excluded,
                               Layout.ExcludedCount, Size, Selected);
}
