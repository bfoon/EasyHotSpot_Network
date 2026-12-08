"""Check the RADIUS path from the box's terminal, and watch logins live while you try a code.

    manage.py ehs_radius_check            # service, firewall, routers, recent decisions
    manage.py ehs_radius_check --watch 60 # …then show every login / usage report as it arrives
"""
import shutil
import subprocess
import time

from django.core.management.base import BaseCommand
from django.utils import timezone

OK, BAD, WARN, INFO = "\033[32m✔\033[0m", "\033[31m✘\033[0m", "\033[33m!\033[0m", "\033[36m·\033[0m"


def run(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return ""


class Command(BaseCommand):
    help = "Check the box's RADIUS for MikroTik hotspots end to end; --watch N shows logins live."

    def add_arguments(self, p):
        p.add_argument("--watch", type=int, default=0, help="seconds to watch logins live")
        p.add_argument("--service", action="store_true",
                       help="only check the service answers (exit 1 if not) — used by updates")

    def handle(self, *a, watch=0, service=False, **o):
        if service:
            from apps.mikrotik.services.radius import selftest
            st = selftest()
            if not st["ok"]:
                self.stderr.write(f"RADIUS service does not answer ({st['error']})")
                raise SystemExit(1)
            self.stdout.write(f"RADIUS service answers in {st['ms']} ms"
                              + (" — but runs old code" if st["stale"] else ""))
            raise SystemExit(2 if st["stale"] else 0)
        from apps.core.models import ApplianceSettings
        from apps.core.services.config_builder import build_cfg
        from apps.mikrotik.models import MikroTik, RadiusEvent
        from apps.mikrotik.services.radius import build_id, selftest
        w = self.stdout.write
        bad = 0

        w("\nEasyHotSpot RADIUS check\n")
        unit = run("systemctl is-enabled ehs-radius 2>&1").strip()
        active = run("systemctl is-active ehs-radius 2>&1").strip()
        if "not-found" in unit or "No such file" in unit or not unit:
            w(f" {BAD} ehs-radius service is not installed — press Apply in the box, or:\n"
              "     install -m0644 /opt/easyhotspot/packaging/systemd/ehs-*.service /etc/systemd/system/ && "
              "systemctl daemon-reload && systemctl enable --now ehs-radius")
            bad += 1
        else:
            w(f" {OK if active == 'active' else BAD} ehs-radius service: {active} ({unit})")
            bad += active != "active"
        st = selftest()
        if st["ok"]:
            w(f" {OK} answers on UDP 1812 in {st['ms']} ms")
            if st["stale"]:
                w(f" {WARN} running code from before the last update (it {st['build']}, disk {build_id()}) — "
                  "systemctl restart ehs-radius")
        else:
            w(f" {BAD} nothing answers on UDP 1812 ({st['error']})")
            bad += 1
        socks = run("ss -lunp 2>/dev/null | grep -E ':(1812|1813|3799) '")
        if socks:
            w(f" {INFO} listening:\n" + "".join(f"     {ln}\n" for ln in socks.strip().splitlines()))

        cfg = build_cfg().get("mikrotik") or {}
        import os
        nft = run("nft list ruleset 2>/dev/null | grep -i 'MikroTik RADIUS'")
        if nft:
            import re
            m = re.search(r"packets (\d+)", nft)
            seen = int(m.group(1)) if m else None
            w(f" {OK} firewall lets RADIUS in from: {', '.join(cfg.get('nas') or [])}"
              + (f" — {seen} packet(s) let in since the last Apply" if seen is not None else ""))
            if seen == 0:
                w(f" {WARN} not one RADIUS packet from a router has reached this box — the router isn't asking, "
                  "or asks another address (see the router's Vouchers tab → Why can't a code log in?)")
        elif os.geteuid() != 0:                     # the console menu isn't root: the rules can't be read here
            w(f" {INFO} firewall: set to let RADIUS in from {', '.join(cfg.get('nas') or []) or 'no router yet'} "
              "(run as root to see the live rules)")
        elif shutil.which("nft"):
            w(f" {BAD} the firewall has no RADIUS rule yet — press Apply in the box")
            bad += 1
        if ApplianceSettings.get().config_dirty:
            w(f" {WARN} the box has changes waiting — press Apply")

        routers = list(MikroTik.objects.filter(enabled=True, mode="hotspot"))
        if not routers:
            w(f" {BAD} no MikroTik in hotspot mode is registered on the box")
            bad += 1
        for mt in routers:
            heard = (f"{int((timezone.now() - mt.last_radius).total_seconds())} s ago" if mt.last_radius else "never")
            addrs = ", ".join(sorted({mt.radius_from, *((mt.setup or {}).get("addresses") or [])}))
            w(f" {OK if mt.connected else BAD} {mt.name}: {'connected' if mt.connected else 'NOT connected — press Connect'}"
              f" · box {mt.box_address or '?'} · last RADIUS {heard}\n     accepted from {addrs}")
            bad += not mt.connected
        strangers = (RadiusEvent.objects.filter(router=None, kind="drop").order_by("-created")
                     .values_list("ip", flat=True)[:50])
        if strangers:
            w(f" {WARN} RADIUS from addresses the box doesn't know: {', '.join(sorted(set(strangers)))} — Connect again")
        w(" Last decisions:")
        rows = []
        for e in RadiusEvent.objects.select_related("router").order_by("-created")[:40][::-1]:
            key = (e.kind, e.ok, e.user, e.detail)
            if rows and rows[-1][0] == key:
                rows[-1][2] += 1
                rows[-1][1] = e
            else:
                rows.append([key, e, 1])
        for _, e, n in rows[-8:]:
            w(f"   {timezone.localtime(e.created):%H:%M:%S} {OK if e.ok else BAD} {e.kind:5} "
              f"{(e.router.name if e.router else e.ip):12} {e.user:14} {e.detail}" + (f"  ×{n}" if n > 1 else ""))
        if not rows:
            w("   none yet — the router has never asked the box")
        w(f"\n {'All good.' if not bad else f'{bad} problem(s) above.'}\n")

        if watch:
            w(f" Watching for {watch} s — log in on the MikroTik portal now…\n")
            seen = RadiusEvent.objects.order_by("-created").values_list("pk", flat=True).first() or 0
            end, n = time.time() + watch, 0
            while time.time() < end:
                for e in RadiusEvent.objects.filter(pk__gt=seen).order_by("pk"):
                    seen, n = e.pk, n + 1
                    w(f"   {timezone.localtime(e.created):%H:%M:%S} {OK if e.ok else BAD} {e.kind:5} "
                      f"{(e.router.name if e.router else e.ip):12} {e.user:14} {e.detail}")
                time.sleep(1)
            if not n:
                w(f" {BAD} nothing arrived. The router never asked the box: on the router check "
                  "/radius (address = this box), /ip hotspot profile (use-radius=yes) and that the code isn't a "
                  "user in /ip hotspot user. If tcpdump is installed: tcpdump -ni any udp port 1812\n")
