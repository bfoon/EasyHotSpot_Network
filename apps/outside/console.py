"""Open from anywhere, on the box's own console (after the unlock): on, off, and a key for the phone in your hand."""
import shutil
import sys

from . import door
from .models import OutsideKey, OutsideSettings

G, R, Y, B, X = "\033[32m", "\033[31m", "\033[33m", "\033[1m", "\033[0m"


def code(text):
    """A QR code made of coloured spaces: the box's own screen has no block letters."""
    import qrcode
    q = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_L)
    q.add_data(text)
    q.make(fit=True)
    rows = q.get_matrix()
    size = shutil.get_terminal_size((80, 25))
    if size.columns < 2 * len(rows) + 2 or size.lines < len(rows) + 4 or not sys.stdout.isatty():
        return ""
    return "\n".join("  " + "".join("\033[40m  " if c else "\033[107m  " for c in r) + X for r in rows)


def _ask(q, default=""):
    return input(f"  {q}" + (f" [{default}]" if default else "") + ": ").strip() or default


def show():
    s, url = OutsideSettings.get(), door.address()
    if not url:
        print("  From outside this box is closed." + (f"\n  {Y}{s.note}{X}" if s.note else ""))
        return False
    from django.utils import timezone
    ends = f"until {timezone.localtime(s.until):%a %d %b %H:%M}" if s.until else "until you close it"
    n = OutsideKey.objects.filter(until__gt=timezone.now()).count()
    print(f"  {G}Open from anywhere{X} {ends}\n\n  {B}{url}{X}\n\n  {n} {'browser has' if n == 1 else 'browsers have'} a key. Without one, only the closed door is seen.")
    return True


def menu():
    is_open = show()
    for t in door.waiting() if is_open else []:
        print(f"\n  {Y}Somebody knocks:{X} {t.name or 'no name'}, {t.browser}, from {t.ip}")
        n = _ask("The number they see (Enter: do not let them in)")
        try:
            door.answer(t.pk, n or None)
            print(f"  {G}Let in.{X}" if n else "  Not let in.")
        except door.DoorError as e:
            print(f"  {R}{e}{X}")
    print("\n   1) " + ("A key for a phone (QR code)\n   2) Close it now" if is_open else "Open it") + "\n   0) Back")
    c = _ask("\n  Enter an option")
    try:
        if not is_open and c == "1":
            print("\n" + "\n".join(f"   {i}) for {t}" if h else f"   {i}) {t}" for i, (h, t) in enumerate(door.HOURS, 1)))
            n = _ask("How long", "1")
            if not n.isdigit() or not 1 <= int(n) <= len(door.HOURS):
                return
            print("  Asking TapTap for an address…\n")
            door.open_up(door.HOURS[int(n) - 1][0], by="the console")
            show()
            if input("\n  Show a key for a phone now? (Y/n) ").strip().lower() not in ("", "y", "yes"):
                return
        elif not (is_open and c == "1"):
            if is_open and c == "2":
                door.close()
                print(f"  {G}Closed.{X} Who was inside is out within two seconds.")
            return
        url, _until = door.new_link()
        art = code(url)
        print((art or f"  This window is too small for the picture. Type this on the phone:\n  {B}{url}{X}")
              + f"\n  Scan it with the phone's camera. It works once, for {door.LINK_MINUTES} minutes.")
    except door.DoorError as e:
        print(f"\n  {R}{e}{X}")
