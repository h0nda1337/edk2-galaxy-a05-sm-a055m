// PID 1 for the isolated A05 QEMU test. No Android services or disk access.
#include <fcntl.h>
#include <inttypes.h>
#include <linux/fb.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/sysinfo.h>
#include <sys/utsname.h>
#include <unistd.h>

#define TEST_SIZE (256UL << 20)

static int display(int serial, const char *release, const struct sysinfo *stats,
                   uint64_t ram, uint64_t last)
{
    struct fb_fix_screeninfo fixed;
    struct fb_var_screeninfo mode;
    int fb = open("/dev/fb0", O_RDONLY);
    int screen = open("/dev/tty1", O_WRONLY | O_NOCTTY);

    if (fb < 0 || screen < 0 || ioctl(fb, FBIOGET_FSCREENINFO, &fixed) ||
        ioctl(fb, FBIOGET_VSCREENINFO, &mode) ||
        mode.xres != 720 || mode.yres != 1600 || mode.bits_per_pixel != 32 ||
        fixed.smem_start != 0x75e50000 ||
        (fixed.line_length != 2880 && fixed.line_length != 2944))
        return 1;
    close(fb);
    dprintf(serial, "A05-PID1 fb0 %ux%ux%u stride %u base 0x%lx\n",
            mode.xres, mode.yres, mode.bits_per_pixel, fixed.line_length, fixed.smem_start);
    int n = dprintf(screen,
        "\033[0m\033[2J\033[?25l"
        "\033[09;09H\033[1;36mA05    /    EDK II                                      QEMU    AARCH64"
        "\033[11;09H\033[0;36m------------------------------------------------------------------------"
        "\033[15;09H\033[1;37mGalaxy A05     SM-A055M"
        "\033[17;09H\033[0;37mLinux %s    |    PID 1"
        "\033[23;09H\033[1;32mEFI handoff verified"
        "\033[25;09H\033[0;37m/sys/firmware/efi/systab is readable."
        "\033[31;09H\033[1;36m01    MEMORY"
        "\033[34;09H\033[0;37mSystem RAM             %10.2f MiB     /proc/iomem"
        "\033[37;09HMemTotal               %10.2f MiB     sysinfo"
        "\033[40;09HMemFree                %10.2f MiB     before test"
        "\033[43;09HLast RAM address           0x%" PRIx64
        "\033[49;09H\033[1;36m02    READ AND WRITE"
        "\033[52;09H\033[0;37m%lu MiB allocated and checked in reverse order."
        "\033[55;09H\033[1;32mPASS    \033[0;37m%lu 64-bit words matched."
        "\033[61;09H\033[1;36m03    EFI FRAMEBUFFER"
        "\033[64;09H\033[0;37m/dev/fb0                   %u x %u    %u bits per pixel"
        "\033[67;09HPhysical address           0x%lx"
        "\033[70;09HBytes per row              %u"
        "\033[79;09H\033[0;36m------------------------------------------------------------------------"
        "\033[81;09H\033[0;37mVirtual hardware    /    Debian kernel    /    No phone attached"
        "\033[0m\033[85;01H",
        release, ram / 1048576., stats->totalram * stats->mem_unit / 1048576.,
        stats->freeram * stats->mem_unit / 1048576., last,
        TEST_SIZE >> 20, TEST_SIZE / sizeof(uint64_t), mode.xres, mode.yres,
        mode.bits_per_pixel, fixed.smem_start, fixed.line_length);
    close(screen);
    return n <= 0;
}

static int exercise_ram(int serial)
{
    volatile uint64_t *memory;
    const uint64_t mask = UINT64_C(0xa055a0555aa55aa5);
    size_t words = TEST_SIZE / sizeof(*memory);
    struct sysinfo stats;
    size_t i;

    if (sysinfo(&stats) || (uint64_t)stats.freeram * stats.mem_unit < 2 * TEST_SIZE)
        return 1;
    memory = mmap(NULL, TEST_SIZE, PROT_READ | PROT_WRITE,
                  MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (memory == MAP_FAILED)
        return 1;
    for (i = 0; i < words; ++i)
        memory[i] = mask ^ i;
    for (i = words; i > 0; --i)
        if (memory[i - 1] != (mask ^ (i - 1)))
            return 1;
    if (munmap((void *)memory, TEST_SIZE))
        return 1;
    dprintf(serial, "A05-PID1 verified %zu words of 64 bits\n", words);
    return 0;
}

int main(void)
{
    struct utsname info;
    char line[256];
    int seen = 0;
    int serial;
    FILE *memory;
    struct sysinfo stats;
    uint64_t start, end, total = 0, highest = 0;

    if (getpid() != 1)
        return 1;
    serial = open("/dev/ttyAMA0", O_WRONLY | O_NOCTTY);
    if (serial < 0)
        serial = STDOUT_FILENO;
    dprintf(serial, "\nA05-PID1 started\n");
    if (uname(&info) != 0 || strcmp(info.machine, "aarch64") ||
        mount("proc", "/proc", "proc", 0, NULL) ||
        mount("sysfs", "/sys", "sysfs", 0, NULL)) {
        dprintf(serial, "A05-PID1 mount or architecture check failed\n");
        goto wait;
    }
    dprintf(serial, "A05-PID1 kernel %s machine %s\n", info.release, info.machine);
    memory = fopen("/proc/meminfo", "r");
    if (memory) {
        while (fgets(line, sizeof(line), memory)) {
            if (!strncmp(line, "MemTotal:", 9) || !strncmp(line, "MemFree:", 8)) {
                dprintf(serial, "A05-PID1 %s", line);
                seen++;
            }
        }
        fclose(memory);
    }
    if (access("/sys/firmware/efi/systab", R_OK) || seen != 2 || sysinfo(&stats)) {
        dprintf(serial, "A05-PID1 missing EFI or memory information\n");
        goto wait;
    }
    dprintf(serial, "A05-PID1 sysinfo %" PRIu64 " bytes\n",
            (uint64_t)stats.totalram * stats.mem_unit);
    memory = fopen("/proc/iomem", "r");
    if (!memory)
        goto wait;
    while (fgets(line, sizeof(line), memory)) {
        if (line[0] != ' ' &&
            (strstr(line, " : System RAM\n") || strstr(line, " : reserved\n")))
            dprintf(serial, "A05-range %s", line);
        if (line[0] != ' ' && strstr(line, " : System RAM\n") &&
            sscanf(line, "%" SCNx64 "-%" SCNx64, &start, &end) == 2 && end >= start) {
            total += end - start + 1;
            if (end > highest)
                highest = end;
        }
    }
    fclose(memory);
    dprintf(serial, "A05-PID1 System RAM %" PRIu64 " bytes last 0x%" PRIx64 "\n",
            total, highest);
    if (!total || exercise_ram(serial)) {
        dprintf(serial, "A05-PID1 memory test failed\n");
        goto wait;
    }
    if (display(serial, info.release, &stats, total, highest)) {
        dprintf(serial, "A05-PID1 framebuffer test failed\n");
        goto wait;
    }
    dprintf(serial, "A05-PID1 EFI handoff verified\n");
wait:
    for (;;)
        pause();
}
