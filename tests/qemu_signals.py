"""Decode A05 firmware progress and errors from a QEMU instruction trace."""

import re
import struct
import time

SEC_WORDS = (0xd2940a7f, 0xf2abd83f)
MMU_WORDS = (0xd2940a9f, 0xf2abd85f)


def signature(first, second):
    return re.compile(
        rb"^(0x[0-9a-f]+):\s+%08x\b[^\n]*\n0x[0-9a-f]+:\s+%08x\b" % (first, second),
        re.I | re.M,
    )


SEC = signature(*SEC_WORDS)
MMU = signature(*MMU_WORDS)
DXE = signature(0xd2940bbf, 0xf2ba1c3f)
DONE = signature(0xd2940bdf, 0xf2ba1c5f)
REJECT = signature(0xd2940a3f, 0xf2bbc03f)


BDS = signature(0xd2940abf, 0xf2b7aa3f)
ARCH_PROTOCOLS = signature(0xd2940adf, 0xf2b7aa5f)
LOAD = signature(0xd2940aff, 0xf2b7aa7f)
APPLICATION = signature(0xd2940b5f, 0xf2bdf43f)
MEMORY = signature(0xd2940b7f, 0xf2bdf45f)
VARIABLE_AND_CLOCK = signature(0xd2940b9f, 0xf2bdf47f)
TIMER = signature(0xd2940bff, 0xf2bdf49f)
SUCCESS = signature(0xd2940b1f, 0xf2b7aa9f)
FAILURE = signature(0xd2940b3f, 0xf2b75a1f)

DIAGNOSTIC = (SEC, MMU, DXE, DONE)
EMMC_DONE = signature(0xd294103f, 0xf2baa23f)
EMMC = DIAGNOSTIC + (EMMC_DONE,)
SERVICES = DIAGNOSTIC + (BDS, ARCH_PROTOCOLS, LOAD, APPLICATION, MEMORY,
                         VARIABLE_AND_CLOCK, TIMER, SUCCESS)
GRAPHICS = signature(0xd2940c3f, 0xf2b8023f)
SERIAL = signature(0xd2940c5f, 0xf2b8025f)
SHELL_START = signature(0xd2940c7f, 0xf2b8027f)
SHELL_EXIT = signature(0xd2940c9f, 0xf2b8029f)
SHELL = SERVICES[:-1] + (GRAPHICS, SERIAL, SHELL_START, SHELL_EXIT, SUCCESS)
LOADER = signature(0xd2940cbf, 0xf2b802bf)
STALE_KEY = signature(0xd2940cdf, 0xf2b802df)
EXIT_EVENT = signature(0xd2940cff, 0xf2b802ff)
EXITED = signature(0xd2940d1f, 0xf2b8031f)
HANDOFF_OK = signature(0xd2940d3f, 0xf2b8033f)
HANDOFF_ERROR = signature(0xd2940d5f, 0xf2b8035f)
RAM_READY = signature(0xd2940e1f, 0xf2b8041f)
RAM_WRITTEN = signature(0xd2940e3f, 0xf2b8043f)
HANDOFF = SHELL[:-2] + (LOADER, EXIT_EVENT, EXITED, HANDOFF_OK)
RAM_WAIT = HANDOFF[:-1] + (RAM_READY,)
RAM_FILL = RAM_WAIT + (RAM_WRITTEN,)
RAM_VERIFIED = RAM_FILL + (HANDOFF_OK,)
RAM_MISMATCH = RAM_FILL + (HANDOFF_ERROR,)
RESET_CALL = signature(0xd2940e5f, 0xf2b8045f)
SHELL_POWER = SHELL[:-2]
RUNTIME_POWER = HANDOFF[:-1] + (RESET_CALL,)
RETRY = SHELL[:-2] + (LOADER, STALE_KEY, EXIT_EVENT, EXITED, HANDOFF_OK)
LINUX_LOAD = signature(0xd2940d7f, 0xf2b8037f)
LINUX_START = signature(0xd2940d9f, 0xf2b8039f)
LINUX_EXIT = signature(0xd2940dbf, 0xf2b803bf)
LINUX = SHELL[:-3] + (LINUX_LOAD, LINUX_START, LINUX_EXIT)
INITRD_COPIED = signature(0xd2940ddf, 0xf2b803df)
RAM_BOOT = LINUX[:-1] + (INITRD_COPIED, LINUX_EXIT)
ALL = SHELL + (REJECT, FAILURE, LOADER, STALE_KEY, EXIT_EVENT, EXITED, HANDOFF_OK, HANDOFF_ERROR, EMMC_DONE,
               LINUX_LOAD, LINUX_START, LINUX_EXIT, INITRD_COPIED, RAM_READY, RAM_WRITTEN, RESET_CALL)
MAX_TRACE = 32 * 1024 * 1024
IRQ = b"Taking exception 5 [IRQ] on CPU 0"
PSCI = re.compile(rb"^Taking exception 13 \[Secure Monitor Call\] on CPU 0\n"
                  rb"\.\.\.from EL([12]) to EL3\n\.\.\.with ESR 0x17/0x[0-9a-f]+\n"
                  rb"\.\.\.handled as PSCI call\n", re.M)
RAW_BLOCK = re.compile(rb"^(0x[0-9a-f]+):[ \t]*\n((?:OBJD-T: [0-9a-f]+\n)+)", re.M)


def decode_block(match):
    # A small TCG-only build can omit Capstone. Its -d in_asm still records
    # every translated instruction as bytes, in lines of at most 32 bytes.
    data = match[2].replace(b"OBJD-T: ", b"").replace(b"\n", b"")
    if b"94d2" not in data:  # All A05 markers start with a movz xzr, #0xa0NN.
        return b""
    code = bytes.fromhex(data.decode("ascii"))
    if len(code) % 4:
        raise RuntimeError("Truncated AArch64 translation block")
    pc = int(match[1], 16)
    return b"".join(b"0x%x: %08x\n" % (pc + i * 4, word)
                    for i, (word,) in enumerate(struct.iter_unpack("<I", code)))


def read_trace(trace, allow_irq, until=None, expect_mismatch=False, power=None):
    if trace.stat().st_size > MAX_TRACE:
        raise RuntimeError("Excessive trace before firmware completion")
    with trace.open("rb") as file:
        log = file.read(MAX_TRACE)
    if b"OBJD-T: " in log:
        log = RAW_BLOCK.sub(decode_block, log)
    if until is not None:
        end = until.search(log)
        if not end:
            raise RuntimeError("No EFI exit notification in the Linux trace")
        # Later exceptions and syscalls belong to the guest kernel. Its
        # progress is checked separately, including its own EFI log.
        log = log[:end.end()]
    if re.search(rb"Invalid (?:read|write) at addr", log):
        raise RuntimeError("Firmware accessed an unmapped emulated device")
    if power:
        level, count, stage = power
        smcs = list(PSCI.finditer(log))
        marker = stage.search(log)
        if (not marker or count not in (1, 2) or len(smcs) != count or
                any(call.start() < marker.end() or int(call[1]) != level for call in smcs)):
            raise RuntimeError("Unexpected PSCI call count, order or exception level")
        log = PSCI.sub(b"", log)
    for event in re.findall(rb"Taking exception [^\n]+\n", log):
        if not allow_irq or event.strip() != IRQ:
            raise RuntimeError(f"Unexpected CPU exception: {event.decode().strip()}")
    if FAILURE.search(log):
        raise RuntimeError("The BDS diagnostic reported an EFI error")
    if not expect_mismatch and HANDOFF_ERROR.search(log):
        raise RuntimeError("The OS-loader exercise stopped after an EFI error")
    return log


def wait_for_marker(qemu, trace, expected, deadline):
    while True:
        if trace.exists():
            log = read_trace(trace, TIMER in expected, expect_mismatch=expected == RAM_MISMATCH)
            if expected[-1].search(log) or REJECT.search(log):
                return
            if REJECT in expected and SEC.search(log):
                raise RuntimeError("SEC accepted an unsupported handoff")
        if qemu.poll() is not None or time.monotonic() >= deadline:
            raise RuntimeError("Firmware did not reach the expected stage")
        time.sleep(0.05)


def verify_trace(trace, expected, pool_end=None, *, psci=None):
    if psci and expected not in (SHELL_POWER, RUNTIME_POWER):
        raise ValueError("Only explicit power tests may issue PSCI calls")
    log = read_trace(trace, TIMER in expected, LINUX_EXIT if LINUX_EXIT in expected else None,
                     expect_mismatch=expected == RAM_MISMATCH,
                     power=(*psci, expected[-1]) if psci else None)
    found = [(match.start(), tag) for tag in ALL if (match := tag.search(log))]
    if tuple(tag for _, tag in sorted(found)) != expected:
        raise RuntimeError("Unexpected order or missing firmware progress markers")
    if TIMER in expected:
        timer_test = log[VARIABLE_AND_CLOCK.search(log).end():TIMER.search(log).start()]
        if IRQ not in timer_test:
            raise RuntimeError("The EFI timer test did not observe an interrupt")
    stages = (DXE, DONE, EMMC_DONE, BDS, APPLICATION, GRAPHICS, SERIAL, SHELL_START, SHELL_EXIT, SUCCESS,
              LOADER, STALE_KEY, EXIT_EVENT, EXITED, HANDOFF_OK, LINUX_LOAD, LINUX_START, LINUX_EXIT,
              INITRD_COPIED, RAM_READY, RAM_WRITTEN, HANDOFF_ERROR, RESET_CALL)
    pcs = {tag: int(tag.search(log)[1], 16) for tag in stages if tag in expected}
    if pool_end is not None:
        for pc in pcs.values():
            if not pool_end - 0x4000000 <= pc < pool_end:
                raise RuntimeError(f"Instruction at {pc:#x} outside the selected RAM pool")
    return pcs
