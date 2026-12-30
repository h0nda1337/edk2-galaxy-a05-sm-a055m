// Android reference. Only use a new, anonymous 256 MiB file in the current
// directory. No device paths, cache flushes on other files or root required.
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <time.h>
#include <unistd.h>
#ifdef A05_TRACE_CLOCK
#include "a05_trace_clock.h"
#endif

#define PAGE 4096U
#define MIB (1024U * 1024U)
#define LENGTH (256U * MIB)
#define RANDOM_COUNT 4096U
#define ROUNDS 3U

static unsigned char residency[LENGTH / PAGE];
static uint64_t samples[RANDOM_COUNT];
static uint32_t data[MIB / 4] __attribute__((aligned(4096)));

static void die(const char *message)
{
    perror(message);
    exit(1);
}

static uint64_t clock_ns(void)
{
    struct timespec ts;
#ifdef A05_TRACE_CLOCK
    if (clock_gettime(CLOCK_BOOTTIME, &ts))
#else
    if (clock_gettime(CLOCK_MONOTONIC_RAW, &ts))
#endif
        die("clock_gettime");
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

static void check_cache(int fd)
{
    void *mapping = mmap(NULL, LENGTH, PROT_NONE, MAP_SHARED, fd, 0);
    if (mapping == MAP_FAILED)
        die("mmap");
    if (mincore(mapping, LENGTH, residency))
        die("mincore");
    if (munmap(mapping, LENGTH))
        die("munmap");
    for (size_t i = 0; i < sizeof(residency); ++i) {
        if (residency[i] & 1) {
            fprintf(stderr, "Data pages resident, rejecting cached measurements\n");
            exit(1);
        }
    }
}

static uint32_t pattern(uint32_t word)
{
    return (word * UINT32_C(2654435761)) ^ UINT32_C(0xa055a055);
}

static int prepare(int write_test)
{
    struct statvfs space;
    if (statvfs(".", &space))
        die("statvfs");
    if (sysconf(_SC_PAGESIZE) != PAGE || space.f_bavail * space.f_frsize < 4ULL * LENGTH) {
        fprintf(stderr, "Need 4 KiB pages and at least 1 GiB free\n");
        exit(1);
    }

    char name[] = "./a05-read-XXXXXX";
    int writer = mkostemp(name, O_CLOEXEC);
    if (writer < 0)
        die("mkostemp");
    int fd = open(name, (write_test ? O_RDWR : O_RDONLY) | O_DIRECT | O_NOFOLLOW | O_CLOEXEC);
    int saved = errno;
    if (unlink(name))
        die("unlink");
    if (fd < 0) {
        errno = saved;
        die("open direct");
    }
    struct stat a, b;
    if (fstat(writer, &a) || fstat(fd, &b))
        die("fstat");
    if (!S_ISREG(a.st_mode) || a.st_dev != b.st_dev || a.st_ino != b.st_ino ||
        a.st_nlink || a.st_size || a.st_uid != geteuid()) {
        fprintf(stderr, "Expected one anonymous empty regular file\n");
        exit(1);
    }
    for (unsigned offset = 0; offset < LENGTH; offset += MIB) {
        for (unsigned i = 0; i < MIB / 4; ++i)
            data[i] = pattern(offset / 4 + i);
        if (pwrite(writer, data, MIB, offset) != MIB)
            die("prepare data");
    }
    if (fdatasync(writer))
        die("fdatasync");
    int error = posix_fadvise(writer, 0, LENGTH, POSIX_FADV_DONTNEED);
    if (error) {
        errno = error;
        die("fadvise");
    }
    if (close(writer))
        die("close writer");
    if (fstat(fd, &b) || b.st_size != LENGTH)
        die("file length");
    check_cache(fd);
    return fd;
}

static int compare(const void *a, const void *b)
{
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return (x > y) - (x < y);
}

static uint64_t percentile(unsigned n, unsigned p)
{
    return samples[(n * p + 99) / 100 - 1];
}

static void run(int fd, unsigned round, unsigned size, int random, int candidate)
{
    unsigned n = random ? RANDOM_COUNT : LENGTH / size;
    if (candidate)
        n = random ? 256 : 16U * MIB / size;
    if (n > sizeof(samples) / sizeof(*samples))
        exit(1);
    check_cache(fd);
    uint32_t page = (candidate ? 1 : round) * 8191U;
    uint64_t sum = 0;
    uint64_t start = clock_ns();
    for (unsigned i = 0; i < n; ++i) {
        // Full-period LCG modulo 65536. No repeated pages within one sample.
        page = (page * 1664525U + 1013904223U) & (LENGTH / PAGE - 1);
        uint32_t offset = random ? page * PAGE : i * size;
        uint64_t t0 = clock_ns();
        ssize_t bytes = pread(fd, data, size, offset);
        uint64_t t1 = clock_ns();
        if (bytes != (ssize_t)size || t1 <= t0) {
            fprintf(stderr, "Short or failed direct read (%zd, errno %d) or invalid timer\n", bytes, errno);
            exit(1);
        }
        if (data[0] != pattern(offset / 4) || data[size / 4 - 1] != pattern((offset + size) / 4 - 1)) {
            fprintf(stderr, "Read data mismatch\n");
            exit(1);
        }
#ifdef A05_TRACE_CLOCK
        trace_record(i, t0, t1);
#endif
        samples[i] = t1 - t0;
        sum += samples[i];
    }
    uint64_t elapsed = clock_ns() - start;
    check_cache(fd);
    qsort(samples, n, sizeof(*samples), compare);
    printf("{\"round\":%u,\"pattern\":\"%s\",\"size\":%u,\"count\":%u,"
           "\"wall_ns\":%" PRIu64 ",\"read_ns\":%" PRIu64 ",\"min_ns\":%" PRIu64
           ",\"p50_ns\":%" PRIu64 ",\"p95_ns\":%" PRIu64 ",\"p99_ns\":%" PRIu64
           ",\"max_ns\":%" PRIu64 ",\"resident_pages_before_after\":[0,0]",
           round, random ? "random" : "sequential", size, n, elapsed, sum,
           samples[0], percentile(n, 50), percentile(n, 95), percentile(n, 99), samples[n - 1]);
#ifdef A05_TRACE_CLOCK
    trace_fields(n);
#endif
    printf("}\n");
    fflush(stdout);
}

// Match the short read workload. Keep all writes inside the new, unlinked
// file. The payload is prepared before the timer, distinct for every row.
static void write_row(int fd, unsigned round, unsigned size, int random)
{
    static uint32_t payload[16U * MIB / 4] __attribute__((aligned(4096)));
    unsigned n = random ? 256U : 16U * MIB / size;
    uint32_t offsets[256], page = 8191U;
    if (n > 256U || n * size > sizeof(payload) || size > sizeof(data))
        exit(1);
    uint32_t state = UINT32_C(0xA055C2D7) ^ (round << 24) ^ size;
    for (unsigned i = 0; i < n * size / 4; ++i) {
        state ^= state << 13;
        state ^= state >> 17;
        state ^= state << 5;
        payload[i] = state;
    }
    for (unsigned i = 0; i < n; ++i) {
        page = (page * 1664525U + 1013904223U) & (LENGTH / PAGE - 1);
        offsets[i] = random ? page * PAGE : i * size;
        if (offsets[i] > LENGTH - size)
            exit(1);
    }
    check_cache(fd);
    uint64_t sum = 0;
    uint64_t start = clock_ns();
    for (unsigned i = 0; i < n; ++i) {
        uint64_t t0 = clock_ns();
        ssize_t bytes = pwrite(fd, payload + i * (size / 4), size, offsets[i]);
        uint64_t t1 = clock_ns();
        if (bytes != (ssize_t)size || t1 <= t0) {
            fprintf(stderr, "Invalid direct write (%zd, errno %d) or timer\n", bytes, errno);
            exit(1);
        }
#ifdef A05_TRACE_CLOCK
        trace_record(i, t0, t1);
#endif
        samples[i] = t1 - t0;
        sum += samples[i];
    }
    uint64_t end = clock_ns();
    if (fdatasync(fd))
        die("fdatasync after writes");
    uint64_t sync_ns = clock_ns() - end;
    check_cache(fd);
    for (unsigned i = 0; i < n; ++i) {
        if (pread(fd, data, size, offsets[i]) != (ssize_t)size ||
            memcmp(data, payload + i * (size / 4), size)) {
            fprintf(stderr, "Direct write readback mismatch\n");
            exit(1);
        }
    }
    check_cache(fd);
    qsort(samples, n, sizeof(*samples), compare);
    printf("{\"round\":%u,\"pattern\":\"%s\",\"size\":%u,\"count\":%u,"
           "\"wall_ns\":%" PRIu64 ",\"write_ns\":%" PRIu64 ",\"min_ns\":%" PRIu64
           ",\"p50_ns\":%" PRIu64 ",\"p95_ns\":%" PRIu64 ",\"p99_ns\":%" PRIu64
           ",\"max_ns\":%" PRIu64 ",\"fdatasync_ns\":%" PRIu64
           ",\"verified_bytes\":%u,\"resident_pages_before_after\":[0,0]",
           round, random ? "random" : "sequential", size, n, end - start, sum,
           samples[0], percentile(n, 50), percentile(n, 95), percentile(n, 99),
           samples[n - 1], sync_ns, size * n);
#ifdef A05_TRACE_CLOCK
    trace_fields(n);
#endif
    printf("}\n");
    fflush(stdout);
}

int main(int argc, char **argv)
{
    if (argc != 2 || geteuid() == 0)
        return 2;
    int candidate = strcmp(argv[1], "--candidate-read-test") == 0;
    int write_test = strcmp(argv[1], "--candidate-write-test") == 0;
#ifdef A05_TRACE_CLOCK
    if ((!candidate && !write_test) || getuid() != 2000 || geteuid() != 2000)
        return 2;
#endif
    if (!candidate && !write_test && strcmp(argv[1], "--temporary-read-test") != 0)
        return 2;
    int fd = prepare(write_test);
    for (unsigned pass = 1; pass <= ROUNDS; ++pass) {
        if (write_test) {
            write_row(fd, pass, MIB, 0);
            write_row(fd, pass, 128U * 1024U, 0);
            write_row(fd, pass, PAGE, 1);
            continue;
        }
        // Match the diagnostic's untimed reference page and short read plan.
        if (candidate && (pread(fd, data, PAGE, 0) != PAGE || data[0] != pattern(0) ||
                          data[PAGE / 4 - 1] != pattern(PAGE / 4 - 1))) {
            fprintf(stderr, "Invalid reference page\n");
            exit(1);
        }
        run(fd, pass, MIB, 0, candidate);
        run(fd, pass, 128U * 1024U, 0, candidate);
        run(fd, pass, PAGE, 1, candidate);
    }
    if (close(fd))
        die("close benchmark");
    return 0;
}
