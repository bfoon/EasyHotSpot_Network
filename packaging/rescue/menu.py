"""EasyHotSpot Rescue: turn live-build's boot menus into ours (GRUB for UEFI, isolinux for older PCs).

    python3 menu.py grub.cfg live.cfg        (either may be missing or empty: it is left alone)

The first live entry becomes "EasyHotSpot Rescue"; copies of it are added for "run from memory" (toram: the stick
can come out once started — one stick for many boxes) and "safe graphics" (nomodeset: screens that stay black).
"""
import re
import sys

ENTRIES = [
    ("EasyHotSpot Rescue", ""),
    ("EasyHotSpot Rescue - run from memory (take the stick out after start)", " toram"),
    ("EasyHotSpot Rescue - safe graphics (black screen)", " nomodeset"),
]


def grub(text):
    m = re.search(r'menuentry\s+"[^"]*"[^{]*\{.*?\n\}', text, re.S)
    if not m or "EasyHotSpot Rescue" in text:
        return text
    block = m.group(0)
    out = []
    for title, extra in ENTRIES:
        b = re.sub(r'menuentry\s+"[^"]*"', f'menuentry "{title}"', block, count=1)
        if extra:
            b = re.sub(r'(\n\s*linux\s+[^\n]*)', lambda x: x.group(1) + extra, b, count=1)
        out.append(b)
    head = "set timeout=10\nset default=0\n"
    text = re.sub(r"^set timeout=.*\n", "", text, flags=re.M)
    return head + text[:m.start()] + "\n".join(out) + text[m.end():]


def isolinux(text):
    m = re.search(r"label [^\n]+\n(?:[ \t]+[^\n]*\n)+", text)
    if not m or "EasyHotSpot Rescue" in text:
        return text
    block = m.group(0)
    out = []
    for i, (title, extra) in enumerate(ENTRIES):
        b = re.sub(r"^label [^\n]+", f"label ehs-rescue-{i}", block, count=1)
        b = re.sub(r"menu label [^\n]+", f"menu label ^{title}", b, count=1)
        if i:
            b = b.replace("menu default\n", "")
        if extra:
            b = re.sub(r"(\n\s*append [^\n]*)", lambda x: x.group(1) + extra, b, count=1)
        out.append(b)
    return text[:m.start()] + "\n".join(out) + text[m.end():]


def main(argv):
    for path, fn in ((argv[1], grub), (argv[2] if len(argv) > 2 else "", isolinux)):
        try:
            with open(path) as f:
                text = f.read()
        except OSError:
            continue
        new = fn(text)
        if new != text:
            with open(path, "w") as f:
                f.write(new)
            print(f"    menu: {path}")


if __name__ == "__main__":
    main(sys.argv)
