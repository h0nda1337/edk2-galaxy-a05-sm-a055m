// QEMU-only display binding. Android's active display size is insufficient
// to identify the pitch or the format of the surface handed off by LK.
#include <A05Display.h>
#include <Library/A05EarlyMemoryLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/FdtLib.h>

STATIC
BOOLEAN
Cell (
  IN CONST VOID   *Fdt,
  IN INT32        Node,
  IN CONST CHAR8  *Name,
  OUT UINT32      *Result
  )
{
  INT32         Bytes;
  CONST UINT32  *Value;

  Value = FdtGetProp (Fdt, Node, Name, &Bytes);
  if ((Value == NULL) || (Bytes != sizeof (*Value))) {
    return FALSE;
  }

  *Result = Fdt32ToCpu (*Value);
  return TRUE;
}

BOOLEAN
EFIAPI
A05CheckMode (
  IN CONST VOID          *Fdt,
  OUT A05_DISPLAY_MODE   *Mode
  )
{
  INT32         Node;
  INT32         Bytes;
  INT32         Chosen;
  CONST CHAR8   *String;
  CONST UINT32  *Reg;

  Chosen = FdtPathOffset (Fdt, "/chosen");
  Node   = FdtPathOffset (Fdt, "/chosen/framebuffer@75e50000");
  if ((Node < 0) || (Chosen < 0) || (FdtAddressCells (Fdt, Chosen) != 2) ||
      (FdtSizeCells (Fdt, Chosen) != 2)) {
    return FALSE;
  }

  String = FdtGetProp (Fdt, Node, "status", &Bytes);
  if ((String == NULL) || (Bytes != sizeof ("okay")) || (CompareMem (String, "okay", Bytes) != 0)) {
    return FALSE;
  }

  String = FdtGetProp (Fdt, Node, "compatible", &Bytes);
  if ((String == NULL) || (Bytes != sizeof ("simple-framebuffer")) ||
      (CompareMem (String, "simple-framebuffer", Bytes) != 0)) {
    return FALSE;
  }

  String = FdtGetProp (Fdt, Node, "format", &Bytes);
  if ((String == NULL) || (Bytes != sizeof ("x8r8g8b8")) ||
      (CompareMem (String, "x8r8g8b8", Bytes) != 0)) {
    return FALSE;
  }

  if (!Cell (Fdt, Node, "width", &Mode->Width) || !Cell (Fdt, Node, "height", &Mode->Height) ||
      !Cell (Fdt, Node, "stride", &Mode->Stride) || (Mode->Width != 720) || (Mode->Height != 1600) ||
      (Mode->Stride < Mode->Width * 4) || ((Mode->Stride & 3) != 0) ||
      (Mode->Stride > A05_LK_FB_SIZE / Mode->Height)) {
    return FALSE;
  }

  Mode->Size = Mode->Height * Mode->Stride;
  Reg = FdtGetProp (Fdt, Node, "reg", &Bytes);
  return (Reg != NULL) && (Bytes == 4 * sizeof (*Reg)) && ((Reg[0] | Reg[2]) == 0) &&
         (Fdt32ToCpu (Reg[1]) == A05_LK_FB_BASE) && (Fdt32ToCpu (Reg[3]) == Mode->Size);
}
