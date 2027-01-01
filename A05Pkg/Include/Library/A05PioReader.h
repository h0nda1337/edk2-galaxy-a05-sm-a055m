// State shared by the Windows virtual miniport and the independent DXE
// reader. No device addresses, partition selection or write commands.
#ifndef A05_PIO_READER_H
#define A05_PIO_READER_H

typedef unsigned char      A05_U8;
typedef unsigned int       A05_U32;
typedef unsigned long long A05_U64;
_Static_assert(sizeof(A05_U8) == 1 && sizeof(A05_U32) == 4 && sizeof(A05_U64) == 8,
               "Requires 8, 32 and 64 bit integers");

#define A05_SECTORS        122142720U
#define A05_SECTOR_SIZE    512U
#define A05_MAX_SECTORS    128U
#define A05_MAX_BYTES      (A05_MAX_SECTORS * A05_SECTOR_SIZE)

enum A05_ERROR {
    A05_OK, A05_ARGUMENT, A05_DEVICE, A05_BUSY, A05_EVENT, A05_TIMER,
    A05_RESPONSE, A05_FIFO, A05_IDENTITY, A05_MBR, A05_HEADER, A05_ARRAY,
    A05_LAYOUT, A05_NOT_READY
};

typedef struct {
    void *context;
    A05_U32 (*read)(void *, A05_U32);
    void (*write)(void *, A05_U32, A05_U32);
    int (*time)(void *, A05_U64 *);
    A05_U64 frequency;
    enum A05_ERROR fault;
    A05_U32 ready;
    // Allocate outside the stack. The StorPort adapter stages complete reads
    // here so a late CRC error cannot expose a partial read to a client.
    A05_U8 scratch[A05_MAX_BYTES];
} A05_PIO_READER;

#endif
