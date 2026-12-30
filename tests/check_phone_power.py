"""Check ResetSystem with a paused QEMU guest. Never connect to a phone."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time

from check_phone_framebuffer import (BASE, CANARY, DTB_ADDRESS, KERNEL_ADDRESS, TIMEOUT,
                                     machine_args, verify_handoff, write_entry)
from check_phone_shell import launch_handoff, prepare_shell, talk
from expanded_memory import add_ram_shape, expected_map
from inspect_fd import inspect_fd
from qemu_monitor import monitor
from qemu_signals import RUNTIME_POWER, SHELL_POWER, verify_trace
from shell_fixture import HEIGHT, make_console
from shell_output import REGION, check_shell_map

# The pinned virt model falls back to SYSTEM_RESET after asking for RESET2.
MODES = {"shutdown": (b"-s", 0x84000008, "guest-shutdown", 1),
         "cold": (b"-c", 0x84000009, "guest-reset", 1),
         "warm": (b"-w", 0x84000009, "guest-reset", 2)}


def check_state(status, events, reason, registers, wanted, runtime, read_word):
    if (status.get("running") is not False or status.get("status") != "shutdown" or
            events != [("SHUTDOWN", {"guest": True, "reason": reason}), ("STOP", {})]):
        raise ValueError(f"Unexpected shutdown sequence: {status!r} {events!r}")
    state = re.search(r"\bPC=\s*([0-9a-f]+)\s+X00=\s*([0-9a-f]+)", registers, re.I)
    if not state or int(state[2], 16) != wanted:
        raise ValueError("Unexpected PSCI function in X0")
    # The pinned QEMU stops at the PC just after the SMC instruction.
    smc = int(state[1], 16) - 4
    if not any(a <= smc <= b - 4 for a, b in runtime) or read_word(smc) != 0xd4000003:
        raise ValueError(f"Expected SMC #0 inside EFI runtime code at {smc:#x}")


def exercise(qemu, endpoint, trace, fixture, pitch, level, mode, after_exit):
    flag, smc, reason, calls = MODES[mode]
    events = []
    with monitor(qemu, endpoint, time.monotonic() + TIMEOUT, events) as (command, read_word):
        if b"Galaxy A05  SM-A055M" not in talk(qemu, trace):
            raise ValueError("Missing A05 Shell")
        mapping = talk(qemu, trace, b"memmap")
        check_shell_map(mapping, expected_map(fixture, KERNEL_ADDRESS, DTB_ADDRESS))
        runtime = [(int(a, 16), int(b, 16) + 1) for kind, a, b, _ in REGION.findall(mapping)
                   if kind == b"RT_Code"]
        if not runtime or not command("query-status")["running"] or events:
            raise ValueError("Expected the running VM and runtime code")
        if after_exit:
            launch_handoff(qemu, trace, b" -" + mode.encode("ascii"))
        else:
            qemu.stdin.write(b"reset " + flag + b"\r")
            qemu.stdin.flush()
        deadline = time.monotonic() + TIMEOUT
        while True:
            status = command("query-status")
            if not status["running"] and events and events[-1][0] == "STOP":
                break
            if time.monotonic() >= deadline or qemu.poll() is not None:
                raise RuntimeError("No guest power event before timeout")
            time.sleep(0.03)
        registers = command("human-monitor-command", {"command-line": "info registers"})
        check_state(status, events, reason, registers, smc, runtime, read_word)
        verify_trace(trace, RUNTIME_POWER if after_exit else SHELL_POWER, psci=(level, calls))
        verify_handoff(command, read_word, endpoint, fixture, level, mode)
        if any(read_word(addr) != CANARY for addr in (BASE - 4, BASE + pitch * HEIGHT)):
            raise ValueError("Power test changed a framebuffer guard")
        stage = "runtime" if after_exit else "shell"
        print(f"EL{level} {stage} {mode}: {calls} PSCI call(s), X0={smc:#x}, {reason} verified.",
              flush=True)
        return {"entry_el": level, "stage": stage, "request": mode, "psci_calls": calls,
                "final_function": hex(smc), "qmp_reason": reason}


def run(directory, firmware, board, model, shape):
    prefix, machine, fixture = prepare_shell(directory, board, model, shape)
    pitch = make_console(fixture)
    entry = directory / "entry.bin"
    tests = []
    for level, active in ((1, prefix), (2, b"")):
        write_entry(entry, prefix=active)
        for after_exit in (False, True):
            for mode in MODES:
                endpoint = directory / f"power-{level}-{int(after_exit)}-{mode}"
                trace = endpoint.with_suffix(".log")
                args = machine_args(model, firmware, fixture, machine, entry, level, len(active),
                                    endpoint, trace, (BASE - 4, BASE + pitch * HEIGHT), "stdio")
                args.extend(["-no-reboot", "-no-shutdown"])
                with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as guest:
                    try:
                        tests.append(exercise(guest, endpoint, trace, fixture, pitch, level, mode,
                                              after_exit))
                    finally:
                        guest.terminate()
                trace.unlink()
    return tests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_ram_shape(parser)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("dtb", type=Path, nargs="?")
    parser.add_argument("--a05-emulator", type=Path, required=True)
    parser.add_argument("--report", type=Path, help="Write checked events to a new JSON file")
    args = parser.parse_args()
    image = args.firmware.resolve(strict=True)
    info = inspect_fd(image.read_bytes())
    if info.profile != "qemu-shell":
        parser.error("Expected A05_LAB_SHELL.fd")
    if args.report and args.report.exists():
        parser.error("Report must have a new name")
    with tempfile.TemporaryDirectory() as temporary:
        tests = run(Path(temporary), image, args.dtb, args.a05_emulator.resolve(strict=True),
                    args.ram_shape)
    if args.report:
        with args.report.open("x", encoding="utf-8") as output:
            json.dump({"profile": info.profile, "firmware_sha256": info.sha256,
                       "ram_shape": args.ram_shape, "hardware_test": False, "tests": tests},
                      output, indent=2)
            output.write("\n")


if __name__ == "__main__":
    main()
