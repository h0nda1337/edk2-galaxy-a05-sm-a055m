"""Small synchronous QMP client for local, single-CPU A05 tests."""

from contextlib import contextmanager
import json
import re
import socket
import time


@contextmanager
def monitor(qemu, endpoint, deadline, events=None):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        while True:
            try:
                client.connect(str(endpoint))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if qemu is None or qemu.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("QEMU did not open its monitor") from None
                time.sleep(0.05)
        client.settimeout(2)
        with client.makefile("rwb") as stream:
            json.loads(stream.readline())

            def command(name, args=None):
                request = {"execute": name}
                if args is not None:
                    request["arguments"] = args
                stream.write(json.dumps(request).encode() + b"\n")
                stream.flush()
                while True:
                    result = json.loads(stream.readline())
                    if events is not None and "event" in result:
                        events.append((result["event"], result.get("data", {})))
                    if "return" in result:
                        return result["return"]
                    if "error" in result:
                        raise RuntimeError(result["error"])

            def read_word(address):
                info = command("human-monitor-command", {"command-line": f"xp /1wx {address:#x}"})
                word = re.search(r":\s*(0x[0-9a-f]+)", info, re.I)
                if word is None:
                    raise RuntimeError(f"QEMU could not read virtual memory: {info}")
                return int(word[1], 16)

            command("qmp_capabilities")
            yield command, read_word
