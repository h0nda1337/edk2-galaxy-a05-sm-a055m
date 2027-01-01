// A private, two-command SCSI client. The gate never owns the MMC registers.
#ifndef A05_SCSI_WINDOW_H
#define A05_SCSI_WINDOW_H
#include <Library/A05PioReader.h>

#define A05_PROBE_LBA 7563264U

typedef int (*A05_WINDOW_FETCH)(A05_PIO_READER *, A05_U32, A05_U32, A05_U32);

typedef struct {
    A05_PIO_READER logical;
    A05_PIO_READER *host;
    const A05_U8 *reference;
    A05_WINDOW_FETCH fetch;
    A05_U32 step;
    A05_U32 calls;
    A05_U32 verified;
    A05_U32 mismatch;
    A05_U32 failed;
} A05_WINDOW;

int A05CheckWindow(A05_WINDOW *w, A05_PIO_READER *host, const A05_U8 *reference,
                   A05_U32 step, A05_WINDOW_FETCH fetch);

#endif
