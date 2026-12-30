// Monochrome 5x7 glyphs drawn into the fourth diagnostic strip. Leave the
// first three stages, hidden columns and the rest of LK's surface untouched.
#include <PiDxe.h>
#include <Library/A05EarlyMemoryLib.h>
#include <Library/ArmLib.h>
#include <Library/HobLib.h>
#include "ReadTest.h"

#define STRIDE  736
#define WIDTH   720
#define FIRST   269
#define HEIGHT  21
#define LINES   4
#define SCALE   2

STATIC_ASSERT (FIRST * STRIDE * 4 >= 3 * SIZE_256KB, "Overlaps stage marks");
STATIC_ASSERT ((FIRST + HEIGHT * LINES) * STRIDE * 4 <= SIZE_1MB, "Outside diagnostic window");

STATIC volatile UINT32  *Screen;
STATIC CONST CHAR8      Letters[] = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ. /-";
STATIC CONST UINT8      Font[][7] = {
  {14,17,19,21,25,17,14}, {4,12,4,4,4,4,14}, {14,17,1,2,4,8,31},
  {30,1,1,14,1,1,30}, {2,6,10,18,31,2,2}, {31,16,16,30,1,1,30},
  {6,8,16,30,17,17,14}, {31,1,2,4,8,8,8}, {14,17,17,14,17,17,14},
  {14,17,17,15,1,2,12},
  {14,17,17,31,17,17,17}, {30,17,17,30,17,17,30}, {15,16,16,16,16,16,15},
  {30,17,17,17,17,17,30}, {31,16,16,30,16,16,31}, {31,16,16,30,16,16,16},
  {15,16,16,23,17,17,15}, {17,17,17,31,17,17,17}, {14,4,4,4,4,4,14},
  {7,2,2,2,2,18,12}, {17,18,20,24,20,18,17}, {16,16,16,16,16,16,31},
  {17,27,21,21,17,17,17}, {17,25,25,21,19,19,17}, {14,17,17,17,17,17,14},
  {30,17,17,30,16,16,16}, {14,17,17,17,21,18,13}, {30,17,17,30,20,18,17},
  {15,16,16,14,1,1,30}, {31,4,4,4,4,4,4}, {17,17,17,17,17,17,14},
  {17,17,17,17,17,10,4}, {17,17,17,21,21,21,10}, {17,17,10,4,10,17,17},
  {17,17,10,4,4,4,4}, {31,1,2,4,8,16,31},
  {0,0,0,0,0,6,6}, {0,0,0,0,0,0,0}, {1,1,2,4,8,16,16}, {0,0,0,31,0,0,0}
};
STATIC_ASSERT (ARRAY_SIZE (Font) + 1 == sizeof (Letters), "Wrong glyph count");

BOOLEAN
A05OpenScreen (
  VOID
  )
{
  VOID              *Hob;
  A05_MEMORY_RANGE  *Range;

  Hob = GetFirstGuidHob (&gA05DiagnosticFramebufferGuid);
  if ((Hob == NULL) || (GET_GUID_HOB_DATA_SIZE (Hob) != sizeof (*Range))) {
    return FALSE;
  }

  Range = GET_GUID_HOB_DATA (Hob);
  if ((Range->Base != A05_LK_FB_BASE) || (Range->Size != A05_LK_FB_SIZE)) {
    return FALSE;
  }

  Screen = (volatile UINT32 *)(UINTN)Range->Base;
  return TRUE;
}

VOID
A05Show (
  IN UINTN        Row,
  IN CONST CHAR8  *Text
  )
{
  volatile UINT32  *Line;
  UINTN            I;
  UINTN            X;
  UINTN            Y;
  UINTN            Glyph;

  if ((Screen == NULL) || (Row >= LINES)) {
    return;
  }

  Line = Screen + (FIRST + Row * HEIGHT) * STRIDE;
  for (Y = 0; Y < HEIGHT; Y++) {
    for (X = 0; X < WIDTH; X++) {
      Line[Y * STRIDE + X] = 0xFF000000;
    }
  }

  for (I = 0; (I < 58) && (Text[I] != 0); I++) {
    for (Glyph = 0; Glyph < ARRAY_SIZE (Font); Glyph++) {
      if (Letters[Glyph] == Text[I]) {
        break;
      }
    }
    if (Glyph == ARRAY_SIZE (Font)) {
      continue;
    }

    for (Y = 0; Y < 7 * SCALE; Y++) {
      for (X = 0; X < 5 * SCALE; X++) {
        if ((Font[Glyph][Y / SCALE] & (16U >> (X / SCALE))) != 0) {
          Line[(Y + 3) * STRIDE + 12 + I * 6 * SCALE + X] = MAX_UINT32;
        }
      }
    }
  }

  ArmDataSynchronizationBarrier ();
}
