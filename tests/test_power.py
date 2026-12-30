"""Synthetic PSCI and QMP evidence. Only explicit power tests allow SMC."""

import tempfile
from pathlib import Path
import unittest

from check_phone_power import check_state
from qemu_signals import (RAM_WAIT, RESET_CALL, RUNTIME_POWER, read_trace, verify_trace)


class PowerTest(unittest.TestCase):
    def test_guest_shutdown(self):
        regs = "PC=000000013fad06a0 X00=0000000084000008"
        runtime = [(0x13fad0000, 0x13fad1000)]

        def events(reason, guest=True):
            return [("SHUTDOWN", {"guest": guest, "reason": reason}), ("STOP", {})]

        def check(sequence, state=regs, regions=runtime, instruction=0xd4000003):
            def read_word(address):
                self.assertEqual(address, 0x13fad069c)
                return instruction

            check_state({"running": False, "status": "shutdown"}, sequence, "guest-shutdown",
                        state, 0x84000008, regions, read_word)

        ok = events("guest-shutdown")
        check(ok)
        for invalid in ([], ok[:-1], ok[::-1], ok * 2, events("host-qmp-quit", False),
                        events("guest-reset"), events("guest-shutdown", False)):
            with self.assertRaises(ValueError):
                check(invalid)
        with self.assertRaises(ValueError):
            check(ok, state=regs[:-1] + "9")
        with self.assertRaises(ValueError):
            check(ok, regions=[(0x13fad06a0, 0x13fad1000)])
        with self.assertRaises(ValueError):
            check(ok, instruction=0xd503201f)

    def test_psci_exceptions_are_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace"
            marker = b"0x1230: d2940e5f\n0x1234: f2b8045f\n"
            event = (b"Taking exception 13 [Secure Monitor Call] on CPU 0\n"
                     b"...from EL1 to EL3\n...with ESR 0x17/0x5e000000\n...handled as PSCI call\n")
            path.write_bytes(marker + event)
            self.assertEqual(read_trace(path, True, power=(1, 1, RESET_CALL)), marker)
            with self.assertRaises(RuntimeError):
                read_trace(path, True)
            with self.assertRaises(ValueError):
                verify_trace(path, RAM_WAIT, psci=(1, 1))
            with self.assertRaises(RuntimeError):
                verify_trace(path, RUNTIME_POWER, psci=(1, 1))  # No SEC to BDS sequence.
            for data in (event + marker, marker, marker + event * 2, marker + event.replace(b"EL1", b"EL2"),
                         marker + event.replace(b"PSCI", b"unknown"), marker + event + b"Taking exception other\n"):
                with self.assertRaises(RuntimeError):
                    path.write_bytes(data)
                    read_trace(path, True, power=(1, 1, RESET_CALL))


if __name__ == "__main__":
    unittest.main()
