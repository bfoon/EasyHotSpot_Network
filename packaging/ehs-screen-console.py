#!/usr/bin/python3 -I
"""Keeps the text console off the Box Pro's front screen (400 x 1280) when the box has another screen.

Linux gives its consoles to the first screen it finds, and that can be the small one: a monitor on the rear plug would
then stay dark. Started by udev for every screen that appears, and before ehs-screen. Root only."""
import fcntl
import glob
import struct
import sys

PUT = 0x4610                                   # FBIOPUT_CON2FBMAP


def screens(root="/sys/class/graphics"):
    out = {}
    for p in sorted(glob.glob(f"{root}/fb[0-9]*")):
        try:
            with open(f"{p}/virtual_size") as f:
                out[int(p.rsplit("fb", 1)[1])] = set(f.read().strip().split(","))
        except (OSError, ValueError):
            continue
    return out


def target(found):
    """The screen the consoles belong on, or None when there is nothing to move."""
    bars = [n for n, s in found.items() if s == {"400", "1280"}]
    rest = [n for n in found if n not in bars]
    return rest[0] if bars and rest else None


def main():
    to = target(screens())
    if to is None:
        return
    with open(f"/dev/fb{to}", "rb", buffering=0) as f:
        for console in range(1, 7):
            try:
                fcntl.ioctl(f, PUT, struct.pack("II", console, to))
            except OSError as e:
                print(f"console {console}: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
