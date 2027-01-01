// Test-only transport shared by the Windows ARM64 miniport and replay tests.
// No physical adapter or general-purpose command API. Read only by default.
#ifndef A05LAB_MSDC_H
#define A05LAB_MSDC_H

#include "../../A05Pkg/Include/Library/A05PioReader.h"
typedef A05_PIO_READER A05_CARD;

#define A05_LAB_BASE       0x0ba00000U
#define A05_LAB_SIZE       0x1000U
#ifdef A05_LAB_DMA
#include "Cow/Dma.h"
#define A05_LAB_TAG        0x41305744U
#elif defined(A05_LAB_COW)
#define A05_LAB_TAG        0x41305743U
#else
#define A05_LAB_TAG        0x41305752U
#endif
#define A05_LAB_ID         0xf8U

enum A05_ERROR A05Open(A05_CARD *card);
#ifdef A05_LAB_COW
enum A05_ERROR A05Flush(A05_CARD *card);
enum A05_ERROR A05WriteOverlay(A05_CARD *card, A05_U64 lba, A05_U32 blocks,
                               const A05_U8 *data, A05_U32 bytes);
#endif
enum A05_ERROR A05Read(A05_CARD *card, A05_U64 lba, A05_U32 sectors,
                       A05_U8 *data, A05_U32 bytes);

typedef struct {
    A05_U32 bytes;
    A05_U8 key;
    A05_U8 asc;
    A05_U8 ascq;
} A05_RESULT;

// The caller supplies an accessible buffer, the actual CDB length and the
// direction from the request. A nonzero key means SCSI CHECK CONDITION.
A05_RESULT A05Scsi(A05_CARD *card, const A05_U8 *cdb, A05_U32 length,
                   int dataIn, A05_U8 *data, A05_U32 bytes);

#endif
