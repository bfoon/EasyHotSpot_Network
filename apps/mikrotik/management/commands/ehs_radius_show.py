"""Everything the box's RADIUS server is set to, in one screen — and, with --live, what each MikroTik is set to.

    sudo ehs radius                 # the box: service, ports, firewall, routers, secrets (hidden), login addresses
    sudo ehs radius --live          # …and read each MikroTik now: /radius, hotspot profiles, walled garden, DNS
    sudo ehs radius --secrets       # show the shared secrets too (to type them on a router by hand)
    sudo ehs radius --router "TapTap K"
Every line that does not match between the box and a router is marked ✘ with what to do.
"""
import subprocess

from django.core.management.base import BaseCommand
from django.utils import timezone

G, R, Y, C, B, X = "\033[32m", "\033[31m", "\033[33m", "\033[36m", "\033[1m", "\033[0m"
OK, BAD, WARN, INFO = f"{G}✔{X}", f"{R}✘{X}", f"{Y}!{X}", f"{C}·{X}"


def run(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:                                       # noqa: BLE001
        return ""


def yes(v):
    return str(v).lower() in ("true", "yes")


class Command(BaseCommand):
    help = "Show the whole RADIUS setup of the box (and, with --live, of every MikroTik)."

    def add_arguments(self, p):
        p.add_argument("--live", action="store_true", help="read every MikroTik now")
        p.add_argument("--secrets", action="store_true", help="show the shared secrets")
        p.add_argument("--router", default="", help="only this router (name or address)")

    def handle(self, *a, live=False, secrets=False, router="", **o):
        from django.db.models import Count, Q

        from apps.mikrotik.models import LoginRoute, MikroTik, RadiusEvent
        from apps.mikrotik.services import routeros
        from apps.mikrotik.services.radius import build_id, selftest
        self.w = w = self.stdout.write
        self.bad = 0

        w(f"\n{B}EasyHotSpot RADIUS server{X}   {timezone.localtime():%Y-%m-%d %H:%M:%S}\n")
        w(f"{B}This box{X}")
        for ln in run("ip -4 -o addr show scope global | awk '{print $2\"  \"$4}'").splitlines():
            w(f"  {INFO} address   {ln}")
        gw = run("ip -4 route show default | head -1")
        if gw:
            w(f"  {INFO} route     {gw}")

        w(f"\n{B}Service{X}")
        active = (run("systemctl is-active ehs-radius 2>&1") or "unknown").splitlines()[0]
        self.mark(active == "active", f"ehs-radius        {active} ({(run('systemctl is-enabled ehs-radius 2>&1') or '-').splitlines()[0][:40]})",
                  "systemctl restart ehs-radius")
        st = selftest()
        self.mark(st["ok"], f"answers on 1812   {str(st.get('ms', '')) + ' ms' if st['ok'] else st.get('error')}"
                  + (f"  {Y}(old code — systemctl restart ehs-radius){X}" if st.get("stale") else ""))
        w(f"  {INFO} code build        {build_id()}")
        socks = run("ss -lunp 2>/dev/null | grep -E ':(1812|1813|3799) ' | awk '{print $5}' | sort -u | tr '\\n' ' '")
        w(f"  {INFO} listening         {socks or '(run as root to see)'}")
        w("  · ports            1812 login (auth) · 1813 usage (accounting) · 3799 kick/change (CoA, box → router)")

        w(f"\n{B}Firewall on the box{X}")
        nft = run("nft list ruleset 2>/dev/null | grep -iE 'MikroTik|mt_nas' | sed 's/^[[:space:]]*//'")
        nas = run("nft list set inet ehs mt_nas 2>/dev/null | tr -d '\\n' | sed 's/.*elements = {\\(.*\\)}.*/\\1/'")
        if nft:
            w(f"  {INFO} routers allowed  {nas.strip() or '(set empty)'}")
            for ln in nft.splitlines()[:8]:
                w(f"  {INFO} {ln[:150]}")
        else:
            w(f"  {WARN} cannot read the rules (run with sudo), or no MikroTik rule yet — press Apply")

        routers = MikroTik.objects.filter(enabled=True)
        if router:
            from apps.core.management.commands.ehs import router_q
            routers = routers.filter(router_q(router))
        w(f"\n{B}Routers (NAS clients){X}")
        if not routers.exists():
            self.mark(False, "no MikroTik registered", "Routers › Add, then Connect")
        since = timezone.now() - timezone.timedelta(minutes=30)
        for mt in routers:
            try:
                box_now = routeros.box_address(mt)
            except OSError as e:
                box_now = f"? ({e})"
            s = mt.setup or {}
            heard = f"{int((timezone.now() - mt.last_radius).total_seconds())} s ago" if mt.last_radius else "never"
            w(f"\n  {B}{mt.name}{X}  {mt.host}  · {mt.get_mode_display().split(' —')[0]} · status {mt.status}"
              f"{' · ' + mt.error if mt.error else ''}")
            w(f"    secret           {mt.radius_secret if secrets else mt.radius_secret[:3] + '•' * 9 + '  (--secrets)'}")
            w(f"    NAS address      {mt.nas_ip or '(any)'}   accepted from: "
              f"{', '.join(sorted({mt.host, *(s.get('addresses') or [])}))}")
            w(f"    box address      now {box_now}   ·   stored {mt.box_address or '—'}"
              + (f"  {R}(differs: Connect again or Check Wi-Fi login){X}" if mt.box_address and mt.box_address != box_now else ""))
            w(f"    hotspot profile  {mt.hotspot_profile or '(all)'}   portal: {mt.get_portal_source_display()}")
            w(f"    RADIUS servers   {', '.join(s.get('radius_servers') or []) or '(box only)'}")
            hv = s.get("hotspot_view") or {}
            for p in hv.get("profiles") or []:
                w(f"    hotspot          {p.get('name')}: address {p.get('hotspot-address') or '—'} · "
                  f"name {p.get('dns-name') or '—'} · login-by {p.get('login-by')} · use-radius {p.get('use-radius')}")
            fol = s.get("follow") or {}
            if fol:
                w(f"    follows box      {fol.get('name')} by MAC {fol.get('mac')}")
            ev = RadiusEvent.objects.filter(router=mt, created__gte=since).values("kind").annotate(
                n=Count("pk"), bad=Count("pk", filter=Q(ok=False)))
            w(f"    last RADIUS      {heard}   last 30 min: "
              + (", ".join(f"{e['kind']} {e['n']}" + (f" ({e['bad']} refused)" if e["bad"] else "") for e in ev) or "nothing"))
            for e in RadiusEvent.objects.filter(router=mt, ok=False).order_by("-created")[:3]:
                w(f"    {R}refused{X}          {timezone.localtime(e.created):%H:%M} {e.user} — {e.detail}")
            if live:
                self.live(mt, box_now)

        strangers = sorted(set(RadiusEvent.objects.filter(router=None, created__gte=since).values_list("ip", flat=True)))
        if strangers:
            self.mark(False, f"RADIUS from unknown addresses: {', '.join(strangers)}", "Connect that router again")

        w(f"\n{B}Login addresses{X} (router DNS → this box → where they go)")
        for r in LoginRoute.objects.all():
            w(f"  {OK if r.active else INFO} {r.name:22} → {r.url if r.go == 'url' else 'captive page (box)'}"
              f"   [{r.get_source_display()}{'' if r.active else ', off'}] opened {r.opens}×")
        if not LoginRoute.objects.exists():
            w(f"  {INFO} none — Routers › Login addresses")
        try:
            from apps.hotspot.models import HotspotSettings
            hs = HotspotSettings.get()
            w(f"  {INFO} box portal host  {hs.portal_host}")
        except Exception:                                   # noqa: BLE001
            pass

        w(f"\n{B + (G + 'All good.' if not self.bad else R + f'{self.bad} problem(s) above.') + X}\n")

    def mark(self, ok, text, fix=""):
        self.w(f"  {OK if ok else BAD} {text}" + ("" if ok or not fix else f"   → {fix}"))
        self.bad += not ok

    def live(self, mt, box):
        from apps.mikrotik.services import routeros
        w = self.w
        try:
            with routeros.api(mt, timeout=20) as c:
                rad = routeros._rows(c, "/radius")
                inc = (routeros._rows(c, "/radius/incoming") or [{}])[0]
                profs = routeros._rows(c, "/ip/hotspot/profile")
                servers = routeros._rows(c, "/ip/hotspot")
                wg = routeros._rows(c, "/ip/hotspot/walled-garden/ip")
                dns = routeros._rows(c, "/ip/dns/static")
                users = [u for u in routeros._rows(c, "/user") if u.get("name") == mt.username]
        except Exception as e:                              # noqa: BLE001
            self.mark(False, f"live: cannot read the router — {routeros.router_message(e)}",
                      "check the box can log in (Routers › Fix login)")
            return
        w(f"    {C}— on the router now —{X}")
        mine = [r for r in rad if "hotspot" in (r.get("service") or "")]
        if not mine:
            self.mark(False, "    /radius: no server for the hotspot", "Connect")
        for r in mine:
            ok = (r.get("address") or "") == box
            self.mark(ok and not yes(r.get("disabled")),
                      f"  /radius {r.get('address')} service={r.get('service')} timeout={r.get('timeout')} "
                      f"src={r.get('src-address') or '-'}{' DISABLED' if yes(r.get('disabled')) else ''}",
                      f"/radius set [find comment~\"EasyHotSpot\"] address={box}")
        self.mark(yes(inc.get("accept")), f"  /radius incoming accept={inc.get('accept')} port={inc.get('port', 3799)}",
                  "/radius incoming set accept=yes")
        used = {s.get("profile") for s in servers if not yes(s.get("disabled"))}
        for s in servers:
            w(f"      server {s.get('name')} on {s.get('interface')} profile {s.get('profile')}"
              f"{' (disabled)' if yes(s.get('disabled')) else ''}")
        for p in profs:
            if p.get("name") not in used:
                continue
            self.mark(yes(p.get("use-radius")),
                      f"  profile {p.get('name')}: use-radius={p.get('use-radius')} login-by={p.get('login-by')} "
                      f"address={p.get('hotspot-address') or '-'} dns-name={p.get('dns-name') or '-'}",
                      f"/ip hotspot profile set {p.get('name')} use-radius=yes")
        boxwg = [x for x in wg if (x.get("dst-address") or "").split("/")[0] == box]
        self.mark(bool(boxwg), f"  walled garden lets phones reach the box ({box}) before login",
                  f"/ip hotspot walled-garden ip add dst-address={box} action=accept comment=\"EasyHotSpot box\"")
        for x in wg:
            if "EasyHotSpot" in (x.get("comment") or "") and x not in boxwg and x.get("dst-address"):
                self.mark(False, f"  walled garden still names an old box address {x.get('dst-address')}",
                          f"/ip hotspot walled-garden ip set {x.get('id')} dst-address={box}")
        names = [d for d in dns if "login address" in (d.get("comment") or "") or "EasyHotSpot" in (d.get("comment") or "")]
        for d in names:
            w(f"      dns {d.get('name')} → {d.get('address')}  ({d.get('comment')})")
        for u in users:
            allowed = u.get("address") or "(anywhere)"
            ok = not u.get("address") or any(a.split("/")[0] == box for a in u["address"].split(","))
            self.mark(ok, f"  login {u.get('name')} allowed from {allowed}",
                      f"/user set {u.get('name')} address={box}/32")
