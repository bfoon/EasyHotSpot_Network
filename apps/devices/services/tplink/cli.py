"""`ehs tplink …` — the TP-Link fleet in the terminal (tables the terminal can ask questions of)."""
from __future__ import annotations

HELP = """ehs tplink scan                       find the TP-Links behind the MikroTiks, see what they are
ehs tplink [list]                     the fleet: model, firmware, where, Wi-Fi, clients, state
ehs tplink show WHO                   everything about one (WHO: its name, ip, mac or the end of its mac)
ehs tplink refresh WHO|all [--force]  log in and read it again (--force: send a password it refused, once)
ehs tplink unlock WHO                 you restarted it (that unlocks a TP-Link): the box may try once more
ehs tplink kind WHO NAME|auto         the library's login for it (auto: read from the router, no password)
ehs tplink reboot WHO                 restart it
ehs tplink wifi WHO 2g|5g|guest2g|guest5g on|off
ehs tplink clients WHO                who is connected to it
ehs tplink reach WHO | unreach WHO    open its page through its MikroTik (a forward) | take the forward away
ehs tplink firmware                   which firmware each model runs, who is behind
ehs tplink password [WHO] [--clear]   the fleet's password (or one router's): asked, never on the line
ehs tplink library status|install|on|off   the open-source login library (GPLv3, 200+ models)

The box never locks a router: a password it refused is not sent again, a locked one is left alone until it
unlocks, and the schedule and rules never spend the last tries (see show WHO → login guard).

With questions:  tplink list where firmware !~ 1.3 | each tplink reboot {mac}
                 tplink list where clients > 20 sort clients desc"""


def find(who):
    from ...models import TPLinkRouter
    w = (who or "").strip().lower()
    if not w:
        raise ValueError("Which one? Its name, ip, mac or the end of its mac (tplink list).")
    qs = TPLinkRouter.objects.select_related("router")
    hit = None
    if _is_ip(w):
        hit = qs.filter(ip=w).first()
    elif ":" in w or "-" in w:
        hit = qs.filter(mac=w.replace("-", ":")).first()
    hit = hit or qs.filter(name__iexact=w).first() or qs.filter(hostname__iexact=w).first()
    if hit:
        return hit
    many = [t for t in qs if t.mac.replace(":", "").endswith(w.replace(":", "")) or w in t.label.lower()]
    if len(many) == 1:
        return many[0]
    if many:
        raise ValueError(f"{who!r} could be {', '.join(t.label for t in many[:6])} — say which.")
    raise ValueError(f"No TP-Link {who!r} (tplink list).")


def _is_ip(w):
    import ipaddress
    try:
        ipaddress.ip_address(w)
        return True
    except ValueError:
        return False


def _guard_text(g):
    if not g:
        return "all well"
    parts = []
    if g.get("locked"):
        from django.utils import timezone
        parts.append(f"locked until {timezone.localtime(g['locked']).strftime('%H:%M')} (restart it, then: unlock)")
    if g.get("refused"):
        parts.append("refused the password: not sent again until it changes (or refresh --force)")
    if g.get("left") is not None:
        parts.append(f"{g['left']} tries left")
    if g.get("fails"):
        parts.append(f"{g['fails']} failed in the last hour")
    return " · ".join(parts)


def _wifi(tp):
    w = (tp.info or {}).get("wifi") or {}
    return " ".join(f"{k}:{'on' if v else 'off'}" for k, v in w.items()) or "-"


def rows(qs=None):
    from ...models import TPLinkRouter
    qs = qs if qs is not None else TPLinkRouter.objects.select_related("router")
    out = []
    for t in qs:
        out.append([t.label, t.model or "?", t.firmware or "-", t.ip or "-", t.mac,
                    t.router.name if t.router_id else "box", t.reach or "can't", t.get_state_display(),
                    (t.info or {}).get("clients", "-"), _wifi(t), t.tags or ""])
    return ["name", "model", "firmware", "ip", "mac", "behind", "reach", "state", "clients", "wifi", "tags"], out


def command(args, table, out, ask_password=None):
    from ...models import TPLinkFleet, TPLinkRouter
    from . import fleet, guard, lib, scan
    from .luci import TPLinkError
    what = (args[0].lower() if args else "list")
    rest = list(args[1:])
    force = "--force" in rest
    rest = [x for x in rest if x != "--force"]
    try:
        if what in ("help", "-h"):
            out(HELP)
        elif what in ("list", "ls"):
            h, r = rows()
            table(r, h)
        elif what == "scan":
            res = scan.scan(out=out)
            out(f"{res['found']} TP-Link(s), {res['new']} new, {res['reachable']} the box can open"
                + (f" · not reached: {'; '.join(res['errors'])}" if res["errors"] else ""))
            h, r = rows()
            table(r, h)
        elif what == "show":
            tp = find(" ".join(rest))
            info = tp.info or {}
            facts = [("name", tp.label), ("model", f"{tp.model} {tp.hardware}".strip() or "?"),
                     ("firmware", tp.firmware or "-"), ("mac", tp.mac), ("ip", tp.ip or "-"),
                     ("behind", tp.router.name if tp.router_id else "the box"), ("found in", tp.found_in),
                     ("reach", (f"through {tp.router.name} port {tp.relay_port}" if tp.reach == "relay" else tp.reach)
                      or "the box can't open it"),
                     ("kind", tp.get_family_display()), ("mode", tp.mode or "-"), ("state", tp.get_state_display()),
                     ("wan", info.get("wan_ip") or "-"), ("lan", info.get("lan_ip") or "-"), ("wifi", _wifi(tp)),
                     ("clients", info.get("clients", "-")), ("cpu", f"{info['cpu']}%" if info.get("cpu") is not None else "-"),
                     ("memory", f"{info['mem']}%" if info.get("mem") is not None else "-"),
                     ("why a TP-Link", ", ".join(tp.signals or []) or "-"), ("tags", tp.tags or "-"),
                     ("last login", tp.last_login.strftime("%Y-%m-%d %H:%M") if tp.last_login else "never"),
                     ("login kind", tp.login_kind or ("read from the router" if lib.available() else "the box's own")),
                     ("login guard", _guard_text(guard.summary(tp))),
                     ("note", tp.error or "-")]
            table([[k, v] for k, v in facts], ["what", "value"])
        elif what == "refresh":
            targets = list(TPLinkRouter.objects.filter(managed=True).exclude(reach="")) if rest[:1] == ["all"] else \
                [find(" ".join(rest))]
            for tp in targets:
                try:
                    fleet.refresh(tp, force=force and len(targets) == 1)      # --force: one router at a time
                    out(f"{tp.label}: {tp.model} {tp.firmware} · {(tp.info or {}).get('clients', 0)} clients")
                except TPLinkError as e:
                    out(f"{tp.label}: {e}")
        elif what == "unlock":
            tp = find(" ".join(rest))
            fleet.restarted(tp, who="terminal")
            try:
                fleet.refresh(tp)
                out(f"{tp.label}: unlocked and read again — {tp.model} {tp.firmware}")
            except TPLinkError as e:
                out(f"{tp.label}: {e}")
        elif what == "kind":
            if len(rest) < 2:
                raise ValueError("tplink kind WHO NAME|auto — NAME one of: " + ", ".join(lib.kinds()[:8]))
            tp, name = find(" ".join(rest[:-1])), rest[-1]
            if name.lower() == "auto":
                name = ""
            elif name not in lib.kinds():
                raise ValueError(f"{name!r}? One of: {', '.join(lib.kinds()[:12])}")
            tp.login_kind = name
            tp.save(update_fields=["login_kind", "updated"])
            out(f"{tp.label}: the library logs in as {name or 'what the router says it is (no password sent)'}.")
        elif what == "reboot":
            tp = find(" ".join(rest))
            fleet.reboot(tp, who="terminal", force=force)
            out(f"{tp.label}: restarting (back in about a minute)")
        elif what == "wifi":
            if len(rest) < 3 or rest[-1].lower() not in ("on", "off"):
                raise ValueError("tplink wifi WHO 2g|5g|guest2g|guest5g on|off")
            tp = find(" ".join(rest[:-2]))
            fleet.wifi(tp, rest[-2], rest[-1].lower() == "on", who="terminal", force=force)
            out(f"{tp.label}: Wi-Fi {rest[-2]} {rest[-1].lower()}")
        elif what == "clients":
            tp = find(" ".join(rest))
            try:
                fleet.refresh(tp)
            except TPLinkError as e:
                out(f"(what it said last time — now: {e})")
            table([[c.get("name") or "-", c.get("ip") or "-", c.get("mac"), c.get("via") or "-"] for c in tp.clients or []],
                  ["name", "ip", "mac", "on"])
        elif what == "reach":
            tp = fleet.reach(find(" ".join(rest)))
            out(f"{tp.label}: " + (f"the box opens its page {('through ' + tp.router.name + ' port ' + str(tp.relay_port)) if tp.reach == 'relay' else 'straight'}"
                                   if tp.reach else tp.error))
        elif what == "unreach":
            tp = find(" ".join(rest))
            n = fleet.forget_reach(tp)
            out(f"{tp.label}: forward removed ({n} rules)")
        elif what == "firmware":
            table([[m["model"], m["hardware"] or "-", m["count"], ", ".join(f"{v} ×{n}" for v, n in m["versions"]),
                    m["newest"], len(m["behind"])] for m in fleet.spread()],
                  ["model", "hardware", "routers", "firmware", "newest here", "behind"])
        elif what == "password":
            clear = "--clear" in rest
            rest = [x for x in rest if x != "--clear"]
            target = find(" ".join(rest)) if rest else None
            pw = "" if clear else (ask_password or __import__("getpass").getpass)("Password: ")
            if target is None:
                f = TPLinkFleet.get()
                f.password = pw
                f.save()
                TPLinkRouter.objects.filter(state__in=("login", "locked")).update(error="")
                out("The fleet's password is " + ("cleared." if clear else "set — it is tried on every router."))
            else:
                target.password = pw
                target.error = ""
                target.save()
                out(f"{target.label}: " + ("its own password cleared (the fleet's is used)." if clear else "password set."))
        elif what == "library":
            sub = (rest[0].lower() if rest else "status")
            f = TPLinkFleet.get()
            if sub == "install":
                from agent import client as agent
                agent.call("python_extra", timeout=900, name=lib.PACKAGE)
                out(f"Installed {lib.PACKAGE} {lib.version()}. Switch it on: tplink library on")
            elif sub in ("on", "off"):
                if sub == "on" and not lib.available():
                    raise ValueError("Install it first: tplink library install")
                f.use_library = sub == "on"
                f.save(update_fields=["use_library", "updated"])
                out(f"The library is {sub}.")
            else:
                out(f"{lib.PACKAGE}: " + (f"installed {lib.version()}" if lib.available() else "not installed")
                    + f" · {'used' if f.use_library and lib.available() else 'not used'} (GPLv3, "
                    "github.com/AlexandrErohin/TP-Link-Archer-C6U)")
        else:
            raise ValueError(HELP)
    except TPLinkError as e:
        raise ValueError(str(e))
