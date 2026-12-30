// Android EL0 only. Sample the architectural counter against the same clock
// as a05_read_bench. No device nodes, system settings or test file.
#define _POSIX_C_SOURCE 200809L
#include <inttypes.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>

struct stamp {
    uint64_t before_ns, ticks, after_ns;
};

static uint64_t frequency(void)
{
    uint64_t hz;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));
    return hz;
}

static uint64_t raw_ns(const struct timespec *time)
{
    return (uint64_t)time->tv_sec * 1000000000 + time->tv_nsec;
}

static int sample(struct stamp *s)
{
    struct timespec a, b;
    if (clock_gettime(CLOCK_MONOTONIC_RAW, &a))
        return 0;
    __asm__ volatile("isb\n\tmrs %0, cntvct_el0\n\tisb" : "=r"(s->ticks) : : "memory");
    if (clock_gettime(CLOCK_MONOTONIC_RAW, &b))
        return 0;
    s->before_ns = raw_ns(&a);
    s->after_ns = raw_ns(&b);
    return s->before_ns <= s->after_ns;
}

int main(void)
{
    if (geteuid() == 0)
        return 2;
    const struct timespec delay = {0, 100000000};
    const uint64_t hz = frequency();
    if (hz < 1000000 || hz > 1000000000)
        return 1;
    for (int i = 0; i < 3; ++i) {
        struct stamp a, b;
        if (!sample(&a) || nanosleep(&delay, NULL) || !sample(&b) ||
            hz != frequency() || b.before_ns <= a.after_ns || b.ticks <= a.ticks)
            return 1;
        printf("{\"hz\":%" PRIu64 ",\"ticks\":%" PRIu64 ",\"min_ns\":%" PRIu64
               ",\"max_ns\":%" PRIu64 "}\n", hz, b.ticks - a.ticks,
               b.before_ns - a.after_ns, b.after_ns - a.before_ns);
    }
    return 0;
}
