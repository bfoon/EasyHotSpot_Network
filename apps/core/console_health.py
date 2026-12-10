"""Box health from the box's own screen and `ehs health` (console, SSH, the web terminal): did the box sleep,
freeze or stop suddenly, why, and the protections that keep it steady."""
import sys
import time

G, R, Y, B, D, X = "\033[32m", "\033[31m", "\033[33m", "\033[34m", "\033[2m", "\033[0m"
if not sys.stdout.isatty():
    G = R = Y = B = D = X = ""
SEV = {"critical": R + "●" + X, "warning": Y + "●" + X, "info": B + "●" + X}


def _ago(t):
    s = time.time() - (t or 0)
    rel = ("just now" if s < 90 else f"{round(s / 60)} min ago" if s < 5400 else
           f"{round(s / 3600)} h ago" if s < 172800 else f"{round(s / 86400)} days ago")
    return time.strftime("%a %d %b %H:%M", time.localtime(t or 0)) + f"  ({rel})"


def show(events=12, verbose=False):
    from . import health
    r = health.report(history=False)
    v = r["verdict"]
    col = {"ok": G, "warning": Y, "critical": R}[v["level"]]
    print(f"\n  {col}{v['title']}{X}\n  {D}{v['text']}{X}")
    if r.get("error"):
        print(f"  {R}{r['error']}{X}")
        return r
    now, up = r.get("now") or {}, r.get("uptime") or 0
    print(f"\n  Up {up // 86400} d {up % 86400 // 3600} h   memory free {now.get('mem_avail_pct', '?')}%   "
          f"waiting: memory {now.get('memory_some', 0)}%  disk {now.get('io_some', 0)}%  processor "
          f"{now.get('cpu_some', 0)}%" + (f"   {now['temp']}°C" if now.get("temp") else ""))
    if r.get("holder"):
        print(f"  {Y}The hotspot service is busy with {r['holder']['cmd']} ({r['holder']['for']} s){X}")
    evs = list(reversed(r.get("events", [])))[:events]
    print(f"\n  {B}What happened{X}" + ("" if evs else f"   {D}nothing — the box watches itself every 10 s{X}"))
    for e in evs:
        n = f" ×{e['count']}" if e.get("count", 1) > 1 else ""
        print(f"  {SEV.get(e.get('severity'), '·')} {e['title']}{n}\n      {D}{_ago(e.get('at'))}{X}")
        if verbose or e.get("severity") == "critical":
            print(f"      {e.get('advice', '')}")
    print(f"\n  {B}Protections{X}")
    for c in r.get("checks", []) + r.get("app", []):
        mark = f"{G}✓{X}" if c["ok"] else (f"{D}–{X}" if c["ok"] is None else f"{Y}!{X}")
        extra = f"  {D}(after a restart){X}" if c.get("pending_reboot") else ""
        print(f"  {mark} {c['title']}{extra}")
        if c["ok"] is False or verbose:
            print(f"      {D}{c['detail']}{X}")
    off = [c["key"] for c in r.get("checks", []) if c["ok"] is False]
    if off:
        print(f"\n  Switch them on: {B}ehs health fix{X}" + (f"   (one: ehs health fix {off[0]})" if off else ""))
    print()
    return r


def fix(keys=None):
    from . import health
    res = health.fix(keys or None)
    if res.get("skipped"):
        print(f"  {res['skipped']}")
    elif res.get("on"):
        print(f"  {G}Switched on:{X} {health.named(res['on'])}")
        if any(k in ("cstate", "aspm") for k in res["on"]):
            print(f"  {Y}It takes effect at the next restart (ehs: menu → Reboot).{X}")
    else:
        print("  Everything was already on.")


def undo(key):
    from . import health
    health.undo(key)
    print(f"  Switched off: {health.named([key])}")


def menu():
    """Console menu option: Box health."""
    show()
    print("   1) Switch on everything recommended\n   2) Show everything (advice, every check)\n   0) Back")
    c = input("\n  Enter an option: ").strip()
    if c == "1":
        fix()
    elif c == "2":
        show(events=40, verbose=True)
