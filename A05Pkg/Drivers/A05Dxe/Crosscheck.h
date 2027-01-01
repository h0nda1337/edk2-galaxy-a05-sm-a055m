// QX1. A synthetic-only, fixed-size comparison with no block I/O interface.
#ifndef A05_CROSSCHECK_H
#define A05_CROSSCHECK_H
#include <Library/A05PioReader.h>

#define A05_CROSS_PAGE   4096U
#define A05_CROSS_TABLE  (32U * A05_SECTOR_SIZE)
#define A05_CROSS_LBA    (A05_SECTORS - 33U)

typedef struct {
    A05_U8 table[A05_CROSS_TABLE];
    A05_U32 complete;
    A05_U32 changes;
    A05_U32 first;
    A05_U32 different[3];
    A05_U32 compared;
    A05_U32 active;
    A05_U32 failed;
} A05_CROSS;

// The callback receives a page number in 0..3. It never receives an LBA.
typedef int (*A05_CROSS_READ)(void *, A05_U32, A05_U8 *);

int A05CrossCapture(A05_CROSS *x, void *context, A05_U8 *page, A05_CROSS_READ read);
int A05CrossCompare(A05_CROSS *x, const A05_U8 *pio, A05_U32 size);
int A05CrossReadPage(void *context, A05_U32 part, A05_U8 *page);
const A05_CROSS *A05CrossEvidence(void);

#endif
