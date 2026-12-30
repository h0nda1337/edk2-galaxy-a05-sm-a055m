#ifndef A05_READ_TEST_H
#define A05_READ_TEST_H

#include <Uefi.h>
#include <A05Storage.h>

#define SECTOR_BYTES       512U
#define SUPER_LBA          1490944U
#define SUPER_SECTORS      18022400U
#define USERDATA_LBA       21979136U
#define WINDOW_LBA         (SUPER_LBA + 2048U)
#define WINDOW_SECTORS     (SIZE_256MB / SECTOR_BYTES)
#define MAX_READ_SECTORS   (SIZE_1MB / SECTOR_BYTES)

typedef struct {
  UINT64       Frequency;
  UINT32       OriginalConfig;
  UINT32       OriginalBlocks;
  UINT32       SectorCount;
  UINT32       Timing;
  CONST CHAR8  *Failure;
  BOOLEAN      Open;
  BOOLEAN      GptVerified;
  BOOLEAN      Verified;
} A05_CARD;

BOOLEAN
A05CardOpen (
  IN OUT A05_CARD  *Card
  );

VOID
A05CardClose (
  IN OUT A05_CARD  *Card
  );

BOOLEAN
A05ReadSectors (
  IN OUT A05_CARD  *Card,
  IN UINT32        Start,
  IN UINT32        Blocks,
  OUT VOID         *Data
  );

BOOLEAN
A05OpenScreen (
  VOID
  );

VOID
A05Show (
  IN UINTN        Row,
  IN CONST CHAR8  *Text
  );

VOID
A05RunReadTest (
  VOID
  );

#endif
