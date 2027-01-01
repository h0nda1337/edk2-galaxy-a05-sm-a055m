#ifndef A05_READ_TEST_H
#define A05_READ_TEST_H

#include <Uefi.h>
#include <A05Storage.h>

#define SECTOR_BYTES       512U
#define SUPER_LBA          1490944U
#define SUPER_SECTORS      18022400U
#define USERDATA_LBA       21979136U
#ifdef A05_MSDC_SYSTEM
// System offset 2964 MiB, identical to the unprivileged EROFS control.
#define WINDOW_LBA         (SUPER_LBA + 2048U + 2964U * 2048U)
#define RECEIVE_BYTES      SIZE_16MB
#else
#define WINDOW_LBA         (SUPER_LBA + 2048U)
#define RECEIVE_BYTES      SIZE_1MB
#endif
#define WINDOW_SECTORS     (SIZE_256MB / SECTOR_BYTES)
#define MAX_READ_SECTORS   (SIZE_1MB / SECTOR_BYTES)
STATIC_ASSERT (WINDOW_LBA + WINDOW_SECTORS <= SUPER_LBA + SUPER_SECTORS, "Read past super");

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
#ifdef A05_MSDC_SYSTEM
  BOOLEAN      Staging;
#ifdef A05_MSDC_OVERLAP
  UINT8        *PreviousHalf;
#endif
#endif
#ifdef A05_MSDC_GPT
  UINT32       DeviceType;
  UINT32       LayoutVariant;
#ifdef A05_MSDC_OBSERVE
  UINT32       Selector;
  UINT32       Gates;
  UINT32       TimingByte;
  UINT32       Revision;
  UINT32       SwitchTime;
#ifdef A05_MSDC_PLL
  UINT32       PllWord;
  UINT32       OtherDivider;
  UINT32       HeaderBytes;
#endif
#endif
#endif
#ifdef A05_MSDC_CLOCK
  UINT32       FirstConfig;
  UINT32       LastConfig;
  UINT32       LastCommand;
  UINT32       LastEvents;
  UINT32       LastResponse;
  BOOLEAN      Sampled;
  BOOLEAN      ClockTouched;
  BOOLEAN      Restored;
#endif
#ifdef A05_MSDC_DMA
  BOOLEAN      Fast;
  BOOLEAN      Quarantine;
#endif
} A05_CARD;

#ifdef A05_MSDC_REOPEN
BOOLEAN
A05SavePrimary (
  IN OUT A05_CARD  *Card,
  IN CONST UINT8   *Header,
  IN CONST UINT8   *Entries,
  IN UINT32        Bytes
  );

BOOLEAN
A05Reopen (
  IN OUT A05_CARD  *Card,
  IN OUT UINT8     *Buffer,
  IN CONST UINT8   *Snapshot
  );

CONST UINT8 *
A05ReopenReference (
  VOID
  );

BOOLEAN
A05ShowReopen (
  IN CONST A05_CARD  *Card
  );
#endif

#ifdef A05_MSDC_OBSERVE
BOOLEAN
A05ObserveClock (
  IN OUT A05_CARD  *Card,
  IN BOOLEAN       First
  );

BOOLEAN
A05RepeatHeader (
  IN OUT A05_CARD  *Card,
  IN OUT UINT8     *Buffer
  );

VOID
A05ShowLink (
  IN CONST A05_CARD  *Card,
  IN CONST CHAR8     *Phase
  );
#endif

#ifdef A05_MSDC_GPT
#include <Protocol/BlockIo.h>

#ifdef A05_MSDC_VERIFY
#ifdef A05_MSDC_SYSTEM
BOOLEAN
A05StageRow (
  IN OUT A05_CARD  *Card,
  IN OUT UINT8     *Buffer,
  IN UINT32        Size,
  IN UINT32        Count,
  IN BOOLEAN       Begin
  );
#endif

BOOLEAN
A05CheckPayload (
  IN OUT A05_CARD           *Card,
  IN EFI_BLOCK_IO_PROTOCOL  *Window,
  IN UINT8                  *Buffer,
  IN CONST UINT8            *Reference
  );

VOID
A05ReleasePayload (
  VOID
  );
#endif

BOOLEAN
A05ReadGpt (
  IN OUT A05_CARD  *Card,
  OUT UINT8        *Buffer
  );

BOOLEAN
A05ReportGpt (
  IN CONST A05_CARD  *Card
  );

BOOLEAN
A05MeasureRounds (
  IN OUT A05_CARD           *Card,
  IN EFI_BLOCK_IO_PROTOCOL  *Window,
  OUT UINT8                 *Buffer,
  IN CONST UINT8            *Reference
  );

VOID
A05ReportRounds (
  VOID
  );
#endif

#ifdef A05_MSDC_CLOCK
VOID
A05ReportHost (
  IN CONST A05_CARD  *Card
  );
#endif

#ifdef A05_MSDC_DMA
// Descriptor page, leading guard, payload, trailing guard, PIO reference.
#define TEST_BYTES   (RECEIVE_BYTES + 4 * SIZE_4KB)
#define DATA_OFFSET  (2 * SIZE_4KB)
BOOLEAN
A05DmaOpen (
  IN OUT A05_CARD  *Card,
  IN UINT8         *Allocation
  );
#else
#define TEST_BYTES   (SIZE_1MB + SIZE_4KB)
#define DATA_OFFSET  0
#endif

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
