#ifndef A05_MSDC_H
#define A05_MSDC_H

#include "ReadTest.h"

#define CFG          (A05_MSDC0_BASE + 0x00)
#define PINS         (A05_MSDC0_BASE + 0x08)
#define EVENTS       (A05_MSDC0_BASE + 0x0C)
#define EVENT_ENABLE (A05_MSDC0_BASE + 0x10)
#define FIFOCS       (A05_MSDC0_BASE + 0x14)
#define RXDATA       (A05_MSDC0_BASE + 0x1C)
#define BUS          (A05_MSDC0_BASE + 0x30)
#define COMMAND      (A05_MSDC0_BASE + 0x34)
#define ARGUMENT     (A05_MSDC0_BASE + 0x38)
#define BUSY         (A05_MSDC0_BASE + 0x3C)
#define RESP0        (A05_MSDC0_BASE + 0x40)
#define BLOCKS       (A05_MSDC0_BASE + 0x50)
#define AUTO_RESP    (A05_MSDC0_BASE + 0x80)
#define DMA_STATUS   (A05_MSDC0_BASE + 0x9C)

#define PIO          BIT3
#define AUTO_OK      BIT3
#define CMD_OK       BIT8
#define DATA_OK      BIT12
#define TIMEOUTS     (BIT4 | BIT9 | BIT14)
#define CRC_ERRORS   (BIT5 | BIT10 | BIT15)
#define TRANSFER     (CMD_OK | DATA_OK | AUTO_OK | TIMEOUTS | CRC_ERRORS)
#define HOST_ERRORS  (BIT28 | BIT19 | BIT18 | BIT17)
#define R1_ERRORS    0xFFFFA080U

#ifdef A05_MSDC_CLOCK
#define CLOCK_OUTPUT   BIT1
#define ACTIVE_CONFIG(Card) ((Card)->OriginalConfig | CLOCK_OUTPUT)
BOOLEAN
A05InspectClock (
  IN OUT A05_CARD  *Card,
  IN OUT UINT32    *Config
  );

BOOLEAN
A05EnableClock (
  IN OUT A05_CARD  *Card
  );

VOID
A05RestoreHost (
  IN OUT A05_CARD  *Card
  );
#else
#define ACTIVE_CONFIG(Card) ((Card)->OriginalConfig)
#endif

#ifdef A05_MSDC_DMA
#define DMA_HIGH     (A05_MSDC0_BASE + 0x8C)
#define DMA_ADDRESS  (A05_MSDC0_BASE + 0x90)
#define DMA_CONTROL  (A05_MSDC0_BASE + 0x98)
#define DMA_EVENTS   (BIT6 | BIT13)

BOOLEAN
A05DmaPrepare (
  IN OUT A05_CARD  *Card,
  IN VOID          *Buffer,
  IN UINT32        Bytes
  );

BOOLEAN
A05DmaPull (
  IN OUT A05_CARD  *Card,
  OUT VOID         *Buffer,
  IN UINT32        Bytes,
  IN UINT64        Begin
  );

#ifdef A05_MSDC_OVERLAP
VOID
A05FinishPair (
  IN OUT A05_CARD  *Card
  );
#endif

VOID
A05DmaClose (
  IN OUT A05_CARD  *Card
  );
#endif

#endif
