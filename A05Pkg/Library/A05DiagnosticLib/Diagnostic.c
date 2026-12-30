#include <PiDxe.h>
#include <Library/A05DiagnosticLib.h>
#include <Library/ArmLib.h>
#include <Library/HobLib.h>

#define STRIP_BYTES  SIZE_256KB

STATIC_ASSERT (STRIP_BYTES * A05StageCount == SIZE_1MB, "Display diagnostic size changed");
STATIC_ASSERT (SIZE_1MB <= A05_LK_FB_SIZE, "Display diagnostic exceeds reservation");

VOID
EFIAPI
A05PaintStage (
  IN CONST A05_MEMORY_RANGE  *Display,
  IN A05_DIAGNOSTIC_STAGE   Stage
  )
{
  volatile UINT32  *Pixel;
  UINTN            Index;
  UINTN            HalfPeriod;

  if ((Display == NULL) || (Display->Base != A05_LK_FB_BASE) ||
      (Display->Size != A05_LK_FB_SIZE) || ((UINTN)Stage >= A05StageCount)) {
    return;
  }

  // One, two, four, then eight white bands. Each stage writes only its
  // own 256 KiB, leaving all earlier evidence in place. Avoid color order
  // assumptions and do not touch any display controller or clock register.
  Pixel = (volatile UINT32 *)(UINTN)(Display->Base + (UINTN)Stage * STRIP_BYTES);
  HalfPeriod = (STRIP_BYTES / sizeof (*Pixel)) >> (Stage + 1);
  for (Index = 0; Index < STRIP_BYTES / sizeof (*Pixel); Index++) {
    Pixel[Index] = ((Index & HalfPeriod) == 0) ? MAX_UINT32 : 0xFF000000;
  }

  ArmDataSynchronizationBarrier ();
}

VOID
EFIAPI
A05PaintStageFromHob (
  IN A05_DIAGNOSTIC_STAGE  Stage
  )
{
  VOID  *Hob;

  Hob = GetFirstGuidHob (&gA05DiagnosticFramebufferGuid);
  if ((Hob != NULL) && (GET_GUID_HOB_DATA_SIZE (Hob) == sizeof (A05_MEMORY_RANGE))) {
    A05PaintStage (GET_GUID_HOB_DATA (Hob), Stage);
  }
}
