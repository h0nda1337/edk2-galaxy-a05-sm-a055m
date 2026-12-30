// Host-side comparison of two independent snapshots of the guest's free pages.
// Read the private QEMU backing file directly, without a second 4 GiB copy.
#define _FILE_OFFSET_BITS 64
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#define BASE UINT64_C(0x40000000)
#define SIZE UINT64_C(0x100000000)
#define MASK UINT64_C(0xa53c69f07e128bd4)

int main(int argc, char **argv)
{
    if (argc != 3 || (strcmp(argv[2], "first") && strcmp(argv[2], "inverse")) ||
        sizeof(size_t) < 8 || __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__)
        return 2;

    int fd = open(argv[1], O_RDONLY);
    struct stat st;
    if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size != SIZE)
        return 2;
    const uint64_t *ram = mmap(NULL, SIZE, PROT_READ, MAP_SHARED, fd, 0);
    close(fd);
    if (ram == MAP_FAILED)
        return 2;

    const uint64_t mask = !strcmp(argv[2], "inverse") ? ~MASK : MASK;
    uint64_t start, end, last = BASE, bytes = 0;
    int scanned;
    while ((scanned = scanf("%" SCNx64 " %" SCNx64, &start, &end)) == 2) {
        if (start < last || end <= start || end > BASE + SIZE || ((start | end) & 4095))
            return 2;
        for (uint64_t addr = start; addr < end; addr += 8) {
            if (ram[(addr - BASE) / 8] != (addr ^ mask)) {
                fprintf(stderr, "Unexpected guest word at 0x%" PRIx64 "\n", addr);
                return 1;
            }
        }
        bytes += end - start;
        last = end;
    }
    if (!bytes || scanned != EOF || ferror(stdin) || munmap((void *)ram, SIZE))
        return 2;
    printf("%" PRIu64 "\n", bytes);
    return 0;
}
