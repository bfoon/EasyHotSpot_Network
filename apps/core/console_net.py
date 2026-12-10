"""The box's address, DHCP server and DNS forwarder — from the box's own screen and `ehs` (console + SSH + the web
terminal).  The console is the safest place to change the box's address: nothing it shows can be cut off.

After an address change the console checks what matters (gateway, internet, DNS, the routers that send logins to
the box) and asks to keep it; no answer in time = the old address comes back by itself.
"""
import ipaddress
import select
import sys
import time

G, R, Y, B, D, X = "\033[32m", "\033[31m", "\033[33m", "\033[34m", "\033[2m", "\033[0m"
if not sys.stdout.isatty():
    G = R = Y = B = D = X = ""


def _ask(q, default=""):
    v = input(f"  {q}" + (f" [{default}]" if default else "") + ": ").strip()
    return v or default


def _yes(q, default=True):
    v = input(f"  {q} ({'Y/n' if default else 'y/N'}) ").strip().lower()
    return default if not v else v.startswith("y")


def port(name=None):
    """A WAN line by name or interface; none given = the first enabled one with an address."""
    from apps.network.models import WanLink
    q = WanLink.objects.filter(enabled=True).exclude(proto="pppoe")
    if name:
        w = q.filter(name=name).first() or q.filter(iface=name).first()
        if not w:
            raise ValueError(f"No internet port called {name!r} — see `ehs ip`.")
        return w
    w = q.order_by("priority", "name").first()
    if not w:
        raise ValueError("No internet (WAN) port yet — run `ehs setup` first.")
    return w


def show(name=None):
    from apps.network import address as A
    from apps.network.models import WanLink
    ws = [port(name)] if name else list(WanLink.objects.filter(enabled=True).exclude(proto="pppoe"))
    if not ws:
        print("\n  No internet (WAN) port yet — run `ehs setup` (or the setup wizard) first.\n")
        return
    for w in ws:
        st = A.status(w)
        how = f"{G}fixed{X}" if st["fixed"] else f"{Y}from DHCP{X}"
        print(f"\n  {B}{w.name}{X} ({w.iface})   {st['address'] or 'no address'}   {how}")
        print(f"     gateway {st['gateway'] or '—'}   DNS {', '.join(st['dns']) or '—'}"
              + (f"   lease from {st['server']}" if st["server"] and not st["fixed"] else ""))
        if st["routers"]:
            print(f"     MikroTik routers sending logins here: {', '.join(st['routers'])}")
        if st["recommend"]:
            print(f"     {Y}Recommended:{X} give it a fixed address — `ehs ip fixed {w.name}`")
        if st["can_serve"]:
            d = (f"{G}ON{X} {w.dhcp_start}–{w.dhcp_end}, gateway {w.dhcp_router or w.gateway}, DNS "
                 f"{', '.join(w.dns_handed())}" if w.serve_dhcp else "off")
            print(f"     DHCP server: {d}    DNS forwarder: {G + 'ON' + X if w.serve_dns else 'off'}")
    print()


# ------------------------------------------------------------------ apply, check, keep
def _checks(w):
    """What matters after an address change: the gateway, the internet, DNS, the MikroTiks."""
    from agent import client as agent
    out = []
    gw = w.gateway
    if gw:
        try:
            r = agent.call("diag", kind="ping", target=gw, iface=w.iface, count=2, timeout=20)
            out.append(("gateway " + gw, r.get("rc") == 0))
        except Exception:
            out.append(("gateway " + gw, False))
    try:
        r = agent.call("diag", kind="ping", target="1.1.1.1", count=2, timeout=20)
        out.append(("internet (1.1.1.1)", r.get("rc") == 0))
    except Exception:
        out.append(("internet (1.1.1.1)", False))
    try:
        r = agent.call("diag", kind="dns", target="taptapnetwork.com", timeout=20)
        out.append(("DNS", bool((r.get("output") or "").strip()) and r.get("rc") == 0))
    except Exception:
        out.append(("DNS", False))
    try:
        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import routeros
        for mt in MikroTik.objects.filter(enabled=True)[:6]:
            try:
                routeros.probe(mt)
                out.append((f"MikroTik {mt.name}", True))
            except Exception:
                out.append((f"MikroTik {mt.name}", False))
    except Exception:
        pass
    return out


def _timed_yes(q, seconds):
    print(f"  {q} (Y/n) — {seconds} s, then it goes back by itself: ", end="", flush=True)
    r, _, _ = select.select([sys.stdin], [], [], seconds)
    if not r:
        print()
        return False
    v = sys.stdin.readline().strip().lower()
    return not v or v.startswith("y")


def apply_and_keep(plan, assume_yes=False, seconds=90):
    """Apply in safe mode, check, ask to keep (or keep when the checks pass with --yes)."""
    from apps.core.services.apply import apply_config, confirm, rollback
    from apps.network import address as A
    from apps.network.models import WanLink
    print(f"\n  Applying in safe mode ({seconds} s to keep it)…")
    rec = apply_config(safe=True, seconds=seconds)
    if rec.status == "failed":
        print(f"  {R}Not applied:{X} {rec.error}")
        return False
    time.sleep(3)                                  # the port takes a moment to come up with its new address
    w = WanLink.objects.get(pk=plan["wan"])
    st = A.status(w)
    print(f"  The box now has {B}{st['address'] or 'no address yet'}{X} on {w.iface}.")
    results = _checks(w)
    for label, ok in results:
        print(f"    {G + '✓' if ok else R + '✗'}{X} {label}")
    good = all(ok for label, ok in results if not label.startswith("MikroTik"))
    if assume_yes:
        keep = good
        print(f"  {'Keeping it' if keep else 'A check failed — going back'} (--yes).")
    else:
        keep = _timed_yes("Keep it?" if good else f"{Y}Some checks failed.{X} Keep it anyway?", seconds - 15)
    if keep:
        confirm()
        out = A.after_change(plan)
        print(f"  {G}✓ Kept.{X}" + "".join(f"\n    {k}: {v}" for k, v in out.items()))
        return True
    rollback()
    print(f"  {Y}Rolled back{X} — the box is back on its previous address.")
    return False


# ------------------------------------------------------------------ the box's address
def fixed(name=None, address=None, gateway=None, dns=None, assume_yes=False, apply=True):
    from apps.network import address as A
    w = port(name)
    st = A.status(w)
    if not address:
        print(f"\n  {B}{w.name}{X} ({w.iface}) has {st['address'] or 'no address'} "
              f"({'fixed' if st['fixed'] else 'from DHCP'}), gateway {st['gateway'] or '—'}.")
        sug = A.suggestions(w, st)
        if sug:
            print("  Addresses you can fix it on:")
            for i, s in enumerate(sug, 1):
                print(f"    {i}) {s['address']:<20} {D}{s['why']}{X}")
        pick = _ask("Number or address/prefix", "1" if sug else "")
        if pick.isdigit() and sug and 1 <= int(pick) <= len(sug):
            address = sug[int(pick) - 1]["address"]
        else:
            address = pick
        gateway = _ask("Gateway (your main router)", st["gateway"] or "")
        dns = _ask("DNS servers the box asks", ",".join(st["dns"]) or "1.1.1.1,8.8.8.8")
    if "/" not in address and st["address"]:
        address = f"{address}/{ipaddress.IPv4Interface(st['address']).network.prefixlen}"
    plan = A.make_fixed(w, address, gateway or st["gateway"], dns, by="console")
    print(f"  Saved: {w.name} → {B}{plan['address']}{X} via {plan['gateway']}.")
    if plan["new"] != plan["old"]:
        print(f"  {Y}Everything that used {plan['old'] or 'the old address'} must use {plan['new']} now{X} — "
              "MikroTik routers are pointed there automatically.")
    if apply and (assume_yes or _yes("Apply it now?")):
        return apply_and_keep(plan, assume_yes)
    print("  Run `ehs apply` when ready.")
    return None


def dhcp(name=None, assume_yes=False, apply=True):
    from apps.network import address as A
    w = port(name)
    if w.serve_dhcp or w.serve_dns:
        print(f"  {Y}The DHCP server / DNS forwarder on this network will be turned off.{X}")
    if not assume_yes and not _yes(f"Let {w.name} get its address from DHCP again?", False):
        return None
    plan = A.make_dhcp(w, by="console")
    if apply and (assume_yes or _yes("Apply it now?")):
        return apply_and_keep(plan, assume_yes)
    return None


def free(name=None):
    from apps.network import address as A
    w = port(name)
    for s in A.suggestions(w, count=6):
        print(f"  {s['address']:<20} {D}{s['why']}{X}")


def check(name, ip):
    from apps.network import address as A
    w = port(name)
    mac = A.in_use(w, ip)
    print(f"  {R}{ip} is used by {mac}{X}" if mac else f"  {G}{ip} looks free{X} (nothing answered)")


# ------------------------------------------------------------------ DHCP server / DNS forwarder
def scan(name=None):
    from apps.network import address as A
    w = port(name)
    print(f"  Asking who hands out addresses on {w.iface}…")
    res = A.other_dhcp(w)
    if res.get("error"):
        print(f"  {R}{res['error']}{X}")
    for s in res["servers"]:
        tag = f"{G}this box{X}" if s["box"] else f"{Y}another server{X}"
        print(f"  {s['server']:<16} {s['mac']}  {tag}  offers {s['offered']}, gateway {s['router'] or '?'}, "
              f"DNS {', '.join(s['dns']) or '?'}")
    if not res["servers"] and not res.get("error"):
        print("  No DHCP server answered.")
    return res


def serve_dhcp(name=None, rng=None, lease="12h", gateway="", dns="box", reserve=True, interactive=False,
               apply=False):
    from apps.network import address as A
    from apps.network.models import suggest_pool
    w = port(name)
    if w.proto != "static":
        raise ValueError(f"Give the box a fixed address on {w.name} first: `ehs ip fixed {w.name}`.")
    lo, hi = suggest_pool(w.network, [w.ip, w.gateway])
    start, end = (rng.split("-", 1) if rng else (lo, hi))
    dns_custom = ""
    if interactive:
        res = scan(w.name)
        others = [s for s in res["servers"] if not s["box"]]
        if others:
            print(f"  {Y}Turn the DHCP off on {', '.join(s['server'] for s in others)} right after this{X} — two "
                  "servers on one network hand out clashing addresses.")
        start = _ask("First address handed out", start)
        end = _ask("Last address handed out", end)
        lease = _ask("Lease time", lease)
        gateway = _ask("Gateway handed out", w.gateway)
        dns = _ask("DNS handed out: box / router / addresses", "box")
        known = A.known_devices(w)
        if known:
            print("  Already on this network: " + ", ".join(f"{d['name']} {d['ip']}" for d in known))
            reserve = _yes("Keep them on their addresses (reservations)?")
    if dns not in ("box", "router"):
        dns, dns_custom = "custom", dns
    w, made = A.serve_dhcp(w, start, end, lease, "" if gateway == w.gateway else gateway, dns, dns_custom,
                           reserve=reserve, by="console")
    print(f"  {G}✓{X} {w.name}: the box will hand out {w.dhcp_start}–{w.dhcp_end} ({w.dhcp_lease}), gateway "
          f"{w.dhcp_router or w.gateway}, DNS {', '.join(w.dns_handed())}"
          + (f"; {len(made)} reserved" if made else "") + ".")
    _maybe_apply(apply or (interactive and _yes("Apply it now?")))


def stop_dhcp(name=None, apply=False):
    from apps.network import address as A
    w = port(name)
    A.stop_dhcp(w)
    print(f"  {w.name}: DHCP server off — turn your router's DHCP back on.")
    _maybe_apply(apply)


def serve_dns(name=None, on=True, apply=False):
    from apps.network import address as A
    w = port(name)
    A.serve_dns(w, on)
    print(f"  {w.name}: DNS forwarder {'on' if on else 'off'}.")
    _maybe_apply(apply)


def _maybe_apply(now):
    if not now:
        print("  Run `ehs apply` to use it.")
        return
    from apps.core.services.apply import apply_config
    rec = apply_config(safe=False)
    print(f"  {G}✓ Applied.{X}" if rec.status != "failed" else f"  {R}Not applied:{X} {rec.error}")


def menu_address():
    """Console menu: the box's address."""
    show()
    print("   1) Fixed address (recommended)\n   2) Back to DHCP\n   3) Find free addresses\n   0) Back")
    c = input("\n  Enter an option: ").strip()
    if c in ("1", "2", "3"):
        name = _ask("Port (name or interface)", port().name)
        {"1": lambda: fixed(name), "2": lambda: dhcp(name), "3": lambda: free(name)}[c]()


def menu_services():
    """Console menu: the box as DHCP server / DNS forwarder on the network behind its internet port."""
    show()
    print("   1) Be the main DHCP server\n   2) Stop being the DHCP server\n   3) DNS forwarder on\n"
          "   4) DNS forwarder off\n   5) Who hands out addresses here?\n   0) Back")
    c = input("\n  Enter an option: ").strip()
    if c not in ("1", "2", "3", "4", "5"):
        return
    name = _ask("Port (name or interface)", port().name)
    if c == "1":
        serve_dhcp(name, interactive=True)
    elif c == "2":
        stop_dhcp(name, apply=_yes("Apply it now?"))
    elif c in ("3", "4"):
        serve_dns(name, c == "3", apply=_yes("Apply it now?"))
    else:
        scan(name)
