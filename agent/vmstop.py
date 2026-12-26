"""ExecStop of a virtual machine: press its power button and wait until it is off (python3 vmstop.py <monitor> <seconds>).
Only the standard library: it runs while the box itself shuts down."""
import json
import os
import socket
import sys
import time


def ask_inside(path):
    """A system that ignores its power button may listen to its guest agent."""
    s = socket.socket(socket.AF_UNIX)
    try:
        s.settimeout(3)
        s.connect(os.path.join(os.path.dirname(path), "qga"))
        s.sendall(b'\xff{"execute":"guest-shutdown","arguments":{"mode":"powerdown"}}\n')
        time.sleep(0.5)
    except OSError:
        pass
    finally:
        s.close()


def main(path, seconds):
    end = time.monotonic() + seconds
    pressed = -99.0
    while time.monotonic() < end:
        s, f = socket.socket(socket.AF_UNIX), None
        try:
            s.settimeout(5)
            s.connect(path)
            f = s.makefile("rw")
            f.readline()
            for cmd in ["qmp_capabilities"] + (["cont", "system_powerdown"] if time.monotonic() - pressed > 20 else []):
                f.write(json.dumps({"execute": cmd}) + "\n")            # (some systems miss the first press: again)
                f.flush()
                while "event" in json.loads(f.readline() or "{}"):
                    pass
            if time.monotonic() - pressed > 20:
                if pressed > 0:
                    ask_inside(path)
                pressed = time.monotonic()
            while time.monotonic() < min(end, pressed + 21):            # held open: it closes when the machine is off
                s.settimeout(max(0.5, min(end, pressed + 21) - time.monotonic()))
                if not f.readline():
                    return 0
        except (TimeoutError, ValueError):
            continue
        except OSError:
            return 0                                                    # nobody there: it is off
        finally:
            for x in (f, s):                                            # QEMU serves one visitor at a time: hang up
                try:
                    if x is not None:
                        x.close()
                except (OSError, ValueError):
                    pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], float(sys.argv[2])))
