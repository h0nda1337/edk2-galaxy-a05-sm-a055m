// Auxiliary Android run only. Join our syscall boundaries to the kernel's
// BOOTTIME clock in host memory. Never publish this intermediate stream.
#ifndef A05_TRACE_CLOCK_H
#define A05_TRACE_CLOCK_H

static uint64_t trace_starts[256], trace_lengths[256];

static void trace_record(unsigned i, uint64_t start, uint64_t end)
{
    if (i >= 256 || start >= end)
        exit(1);
    trace_starts[i] = start;
    trace_lengths[i] = end - start;
}

static void trace_fields(unsigned count)
{
    if (!count || count > 256)
        exit(1);
    printf(",\"tid\":%d,\"begin_ns\":[", (int)getpid());
    for (unsigned i = 0; i < count; ++i)
        printf("%s%" PRIu64, i ? "," : "", trace_starts[i]);
    printf("],\"ns\":[");
    for (unsigned i = 0; i < count; ++i)
        printf("%s%" PRIu64, i ? "," : "", trace_lengths[i]);
    printf("]");
}

#endif
