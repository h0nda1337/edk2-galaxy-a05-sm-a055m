// Read-only One UI control for SM-A055M A055MUBUGDZB2. No device nodes,
// writable descriptors, anonymous data files, app data or caller-selected paths.
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <fcntl.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/statvfs.h>
#include <sys/sysmacros.h>
#include <time.h>
#include <unistd.h>
#ifdef A05_TRACE_CLOCK
#include "a05_trace_clock.h"
#endif

#define PAGE 4096U
#define MIB 1048576U
#define START_PAGE 758784U
#define RANDOM_COUNT 256U
#define LINEAR (16U * MIB)
#define LINEAR_CRC 0xcdf9ab85U
#define RANDOM_CRC 0xd9c49855U
#define EROFS_MAGIC 0xe0f5e1e2

// EROFS block of file byte zero, file length, APK name. Only the complete
// 4 KiB pages of each first, uncompressed extent are eligible.
struct extent {
    unsigned first, size;
    const char *name;
};
static const struct extent files[] = {
    {757098, 101085968, "SamSungCamera"},
    {781777, 65597284, "SamsungAccount"},
    {797791, 16558314, "SamsungBilling"},
    {801983, 46286043, "SamsungCloudClient"},
    {813283, 53148509, "SamsungContacts"},
};
#define FILES (sizeof(files) / sizeof(files[0]))
static int handles[FILES];
static dev_t filesystem;
static unsigned char snapshot[LINEAR + MIB] __attribute__((aligned(PAGE)));
static unsigned char buffer[LINEAR] __attribute__((aligned(PAGE)));

struct request {
    int fd;
    off_t offset;
};
struct stats {
    uint64_t reads, sectors, written, active, discarded;
};

static void require(int good, const char *reason)
{
    if (!good) {
        fprintf(stderr, "%s\n", reason);
        exit(1);
    }
}

static uint64_t clock_ns(void)
{
    struct timespec ts;
#ifdef A05_TRACE_CLOCK
    require(clock_gettime(CLOCK_BOOTTIME, &ts) == 0, "Boot timer failed");
#else
    require(clock_gettime(CLOCK_MONOTONIC_RAW, &ts) == 0, "Timer failed");
#endif
    return (uint64_t)ts.tv_sec * 1000000000U + ts.tv_nsec;
}

static uint32_t crc32(const unsigned char *data, size_t size)
{
    uint32_t table[256];
    for (uint32_t i = 0; i < 256; ++i) {
        uint32_t v = i;
        for (int j = 0; j < 8; ++j)
            v = (v >> 1) ^ (v & 1 ? 0xedb88320U : 0);
        table[i] = v;
    }
    uint32_t crc = UINT32_MAX;
    for (size_t i = 0; i < size; ++i)
        crc = table[(crc ^ data[i]) & 255U] ^ (crc >> 8);
    return ~crc;
}

static void open_files(void)
{
    for (size_t i = 0; i < FILES; ++i) {
        char path[256];
        int n = snprintf(path, sizeof(path), "/system/priv-app/%s/%s.apk",
                         files[i].name, files[i].name);
        require(n > 0 && (size_t)n < sizeof(path), "Bad pathname");
        int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_DIRECT);
        require(fd >= 0, "Direct open failed");
        struct stat st;
        struct statfs fs;
        int flags = fcntl(fd, F_GETFL);
        require(flags >= 0 && (flags & O_DIRECT) && (flags & O_ACCMODE) == O_RDONLY &&
                !fstat(fd, &st) && !fstatfs(fd, &fs) &&
                S_ISREG(st.st_mode) && st.st_uid == 0 && st.st_size == files[i].size &&
                fs.f_type == EROFS_MAGIC && fs.f_bsize == PAGE && (fs.f_flags & ST_RDONLY),
                "Expected read-only factory EROFS files with O_DIRECT");
        if (i == 0)
            filesystem = st.st_dev;
        require(st.st_dev == filesystem, "Inconsistent system volume");
        handles[i] = fd;
    }
}

static struct request locate(unsigned page, unsigned size)
{
    require(page < 65536 && size && size % PAGE == 0 && size / PAGE <= 65536 - page,
            "Read outside the control window");
    unsigned block = START_PAGE + page;
    struct request req = {-1, 0};
    for (size_t i = 0; i < FILES; ++i) {
        if (block >= files[i].first &&
            block + size / PAGE <= files[i].first + files[i].size / PAGE) {
            require(req.fd == -1, "Ambiguous system extent");
            req.fd = handles[i];
            req.offset = (off_t)(block - files[i].first) * PAGE;
        }
    }
    require(req.fd >= 0, "Request crosses an extent");
    return req;
}

// st_dev identifies the live, read-only logical device. The factory layout
// and previous ADB inventory identify super as mmcblk0p44. Never open either.
static void counters(struct stats out[2])
{
    FILE *f = fopen("/proc/diskstats", "re");
    require(f != NULL, "No block counters");
    char line[512], name[64];
    unsigned seen = 0;
    while (fgets(line, sizeof(line), f)) {
        unsigned maj, min;
        struct stats s;
        int n = sscanf(line, "%u %u %63s %" SCNu64 " %*u %" SCNu64
                       " %*u %*u %*u %" SCNu64 " %*u %" SCNu64
                       " %*u %*u %*u %*u %" SCNu64,
                       &maj, &min, name, &s.reads, &s.sectors, &s.written, &s.active, &s.discarded);
        if (n != 8)
            continue;
        int root = makedev(maj, min) == filesystem;
        if (!root && strcmp(name, "mmcblk0p44") != 0)
            continue;
        require(!root || strncmp(name, "dm-", 3) == 0, "Expected dynamic system partition");
        unsigned index = root ? 0 : 1;
        require(!(seen & (1U << index)), "Duplicate device counters");
        out[index] = s;
        seen |= 1U << index;
    }
    require(seen == 3 && !ferror(f) && fclose(f) == 0, "Missing system or super counters");
}

static void read_row(unsigned pass, unsigned size)
{
    unsigned random = size == PAGE;
    unsigned bytes = random ? MIB : LINEAR;
    unsigned count = bytes / size;
    struct request req[RANDOM_COUNT];
#ifndef A05_TRACE_CLOCK
    uint64_t ns[RANDOM_COUNT];
#endif
    uint32_t page = 8191;
    unsigned char *reference = snapshot + (random ? LINEAR : 0);
    unsigned char *dst = pass ? buffer : reference;
    require(count <= RANDOM_COUNT, "Bad workload");
    for (unsigned i = 0; i < count; ++i) {
        page = (page * 1664525U + 1013904223U) & 65535U;
        req[i] = locate(random ? page : i * (size / PAGE), size);
    }

    struct stats before[2], after[2];
    memset(dst, 0xa5, bytes);
    counters(before);
    uint64_t start = clock_ns();
    for (unsigned i = 0; i < count; ++i) {
        uint64_t t0 = clock_ns();
        ssize_t got = pread(req[i].fd, dst + i * size, size, req[i].offset);
        uint64_t t1 = clock_ns();
        require(got == (ssize_t)size && t1 > t0, "Bad pread or clock");
#ifdef A05_TRACE_CLOCK
        trace_record(i, t0, t1);
#else
        ns[i] = t1 - t0;
#endif
    }
    uint64_t wall = clock_ns() - start;
    counters(after);

    uint32_t crc = crc32(dst, bytes);
    require(crc == (random ? RANDOM_CRC : LINEAR_CRC), "Factory reference CRC mismatch");
    require(!pass || memcmp(dst, reference, bytes) == 0, "Read differs from snapshot");
    for (unsigned k = 0; k < 2; ++k) {
        require(after[k].sectors >= before[k].sectors + bytes / 512 &&
                after[k].reads > before[k].reads &&
                after[k].written == before[k].written &&
                after[k].discarded == before[k].discarded, "Inconsistent read counters");
    }
    if (!pass)
        return;
    printf("{\"round\":%u,\"size\":%u,\"wall_ns\":%" PRIu64 ",\"crc32\":\"%08" PRIx32 "\"",
           pass, size, wall, crc);
    for (unsigned k = 0; k < 2; ++k)
        printf(",\"%s\":[%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 "]",
               k ? "super" : "system", after[k].reads - before[k].reads,
               after[k].sectors - before[k].sectors, before[k].active, after[k].active);
#ifdef A05_TRACE_CLOCK
    trace_fields(count);
#else
    printf(",\"ns\":[");
    for (unsigned i = 0; i < count; ++i)
        printf("%s%" PRIu64, i ? "," : "", ns[i]);
    printf("]");
#endif
    printf("}\n");
    fflush(stdout);
}

int main(int argc, char **argv)
{
    (void)argv;
    require(argc == 1 && getuid() == 2000 && geteuid() == 2000 && sysconf(_SC_PAGESIZE) == PAGE,
            "Use unprivileged Android shell, no arguments");
    open_files();
    // Untimed reference also primes the mapping and verity metadata.
    read_row(0, 128U * 1024U);
    read_row(0, PAGE);
    for (unsigned pass = 1; pass <= 3; ++pass) {
        struct request ref = locate(0, PAGE);
        require(pread(ref.fd, buffer, PAGE, ref.offset) == PAGE &&
                memcmp(buffer, snapshot, PAGE) == 0, "Reference read failed");
        read_row(pass, MIB);
        read_row(pass, 128U * 1024U);
        read_row(pass, PAGE);
    }
    for (size_t i = 0; i < FILES; ++i)
        require(close(handles[i]) == 0, "Close failed");
    return 0;
}
