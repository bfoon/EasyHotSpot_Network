"""ehs-sim — command line for EasyHotSpot Lab.

  ehs-sim doctor  --iface eth1                       check this machine can run the lab
  ehs-sim run     market-day --iface eth1 [...]      run a scenario, live dashboard on :8090
  ehs-sim serve   --iface eth1                       start the dashboard and pick a scenario there
  ehs-sim sink    [--port 80]                        a fake internet for machines on the WAN side
  ehs-sim scenarios                                  list the scenarios and personas
  ehs-sim cleanup                                    remove devices left by a crashed run
"""
import argparse
import asyncio
import logging
import os
import signal
import sys
import time

from . import __version__, netns, scenario, sink
from .engine import Engine
from .personas import kinds
from .server import Server


def _engine(a):
    mode = "builtin" if a.builtin else "external"
    internet = a.internet or ("builtin" if a.builtin else "real")
    return Engine(iface=a.iface, mode=mode, internet=internet, api=a.api, token=a.token or os.environ.get("EHS_LAB_TOKEN"),
                  codes=a.codes, data_dir=a.reports, seed=a.seed, portal=a.portal)


def _common(p):
    p.add_argument("--iface", help="NIC (macvlan) or bridge (veth) on the hotspot side")
    p.add_argument("--api", help="EasyHotSpot base URL for vouchers and the Shield view, e.g. http://192.168.1.10")
    p.add_argument("--token", help="EasyHotSpot Lab token (Lab page → External lab), or env EHS_LAB_TOKEN")
    p.add_argument("--codes", help="file with one voucher code per line (when there is no API token)")
    p.add_argument("--internet", help="builtin | real | http://sink-address  (default: real; builtin on the box)")
    p.add_argument("--portal", help="portal base URL if your portal is not found by redirect")
    p.add_argument("--reports", default=os.path.abspath("ehs-lab-reports"), help="where reports are written")
    p.add_argument("--seed", type=int, help="random seed for a repeatable crowd")
    p.add_argument("--listen", default="0.0.0.0:8090", help="dashboard address (host:port)")
    p.add_argument("--lab-token", default=os.environ.get("EHS_LAB_UI_TOKEN"), help="protect the dashboard with this token")
    p.add_argument("--builtin", action="store_true", help=argparse.SUPPRESS)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ehs-sim", description="EasyHotSpot Lab — crowd & attack simulator")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")
    d = sub.add_parser("doctor")
    d.add_argument("--iface")
    r = sub.add_parser("run")
    r.add_argument("scenario", help="scenario key (see `ehs-sim scenarios`) or a .toml file")
    r.add_argument("--devices", type=int)
    r.add_argument("--duration")
    r.add_argument("--ramp")
    r.add_argument("--no-dashboard", action="store_true")
    _common(r)
    s = sub.add_parser("serve")
    _common(s)
    k = sub.add_parser("sink")
    k.add_argument("--port", type=int, default=80)
    sub.add_parser("scenarios")
    sub.add_parser("cleanup")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if a.cmd == "doctor":
        bad = 0
        for ok, msg in netns.doctor(a.iface):
            print(("  ✔ " if ok else "  ✘ ") + msg)
            bad += not ok
        return 1 if bad else 0
    if a.cmd == "scenarios":
        for sc in scenario.catalogue():
            print(f"{sc['icon']} {sc['key']:<18} {sc['devices']:>5} devices  {sc['name']} — {sc['description']}")
        print()
        for k_, ps in kinds().items():
            print(f"{k_}: " + ", ".join(f"{p['icon']} {p['key']}" for p in ps))
        return 0
    if a.cmd == "cleanup":
        n = asyncio.run(netns.cleanup_all())
        asyncio.run(netns.destroy_internet())
        print(f"removed {n} lab namespaces")
        return 0
    if a.cmd == "sink":
        try:
            asyncio.run(sink.serve_forever(a.port))
        except KeyboardInterrupt:
            pass
        return 0
    if a.cmd in ("run", "serve"):
        if os.geteuid() != 0:
            print("ehs-sim needs root (it creates network namespaces). Try: sudo ehs-sim ...", file=sys.stderr)
            return 2
        netns.raise_nofile()
        return asyncio.run(_serve(a))
    ap.print_help()
    return 0


async def _serve(a):
    eng = _engine(a)
    host, _, port = a.listen.rpartition(":")
    srv = None
    if not getattr(a, "no_dashboard", False):
        srv = await Server(eng, token=a.lab_token).start(host or "0.0.0.0", int(port))
        print(f"Lab dashboard: http://{host if host not in ('', '0.0.0.0') else '<this-machine>'}:{port}/"
              + (f"?token={a.lab_token}" if a.lab_token else ""), flush=True)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda: (eng.stop(), stop.set()) if eng.status in ("preparing", "running")
                                    and not stop.is_set() else stop.set())
        except NotImplementedError:
            pass
    if a.cmd == "run":
        sc = scenario.load(a.scenario)
        for k_, v in (("devices", a.devices), ("duration", a.duration), ("ramp", a.ramp)):
            if v:
                sc[k_] = v
        sc = scenario.normalise({k_: v for k_, v in sc.items() if not k_.endswith("_s")})
        task = eng.start(sc)
        last = 0
        while not task.done():
            await asyncio.sleep(1)
            if time.monotonic() - last >= 5:
                last = time.monotonic()
                st = eng.state()
                k_ = st["kpis"]
                tti = (k_.get("internet_ms") or {}).get("p50")
                print(f"[{int(st['elapsed']):>5}s] {st['phase'][:40]:<40} online {st['totals']['online']:>5}  "
                      f"joining {st['totals']['joining']:>4}  failed {st['totals']['states'].get('failed', 0):>4}  "
                      f"blocked {st['totals']['blocked']:>3}  "
                      f"tti p50 {('%.1fs' % (tti / 1000)) if tti else '–':>6}  {st['series'].get('mbps', [0])[-1] if st['series'].get('mbps') else 0:>7} Mb/s",
                      flush=True)
        st = eng.state()
        print()
        if st.get("grade"):
            print(f"Grade {st['grade']['letter']} ({st['grade']['score']}/100)")
        for f in st["findings"]:
            print(f"  [{f['level']:>4}] {f['title']} — {f['detail']}")
        if eng.last_report:
            print(f"\nReport: {eng.last_report}")
        if srv:
            srv.close()
        return 0 if eng.status == "done" else 1
    await stop.wait()
    if eng.task and not eng.task.done():
        eng.stop()
        await asyncio.wait([eng.task], timeout=120)
    return 0


if __name__ == "__main__":
    sys.exit(main())
