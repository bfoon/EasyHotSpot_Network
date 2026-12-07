"""ehs-sim — command line for EasyHotSpot Lab.

  ehs-sim doctor  --iface eth1                       check this machine can run the lab
  ehs-sim run     market-day --iface eth1 [...]      run a scenario, live dashboard on :8090
  ehs-sim serve   --iface eth1                       start the dashboard and pick a scenario there
  ehs-sim sink    [--port 80]                        a fake internet for machines on the WAN side
  ehs-sim scenarios                                  list the scenarios and personas
  ehs-sim cleanup                                    remove devices left by a crashed run (Linux)
  ehs-sim interfaces                                 list network adapters (Windows / pcap backend)
  ehs-sim wizard                                     guided start (what "EasyHotSpot Lab.bat" runs)

On Linux every device is a network namespace (needs root).  On Windows every device is a virtual NIC
in a user-space network stack that talks through Npcap (--backend pcap; the default on Windows).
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
                  codes=a.codes, data_dir=a.reports, seed=a.seed, portal=a.portal, backend=a.backend)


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
    p.add_argument("--backend", default="auto", choices=["auto", "netns", "pcap"],
                   help="netns (Linux namespaces) or pcap (user-space stack — Windows); auto picks")
    p.add_argument("--builtin", action="store_true", help=argparse.SUPPRESS)


def main(argv=None):
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw[:1] == ["printers"]:                 # virtual IPP Everywhere printers (test the print server)
        from .fakeprinter import main as printers_main
        return printers_main(raw[1:])
    if raw[:1] == ["printstorm"]:               # many people printing at once to the box's queues
        from .fakeprinter import storm
        return storm(raw[1:])
    ap = argparse.ArgumentParser(prog="ehs-sim", description="EasyHotSpot Lab — crowd & attack simulator "
                                 "(also: `ehs-sim printers` virtual printers, `ehs-sim printstorm` print load test)")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")
    d = sub.add_parser("doctor")
    d.add_argument("--iface")
    d.add_argument("--backend", default="auto", choices=["auto", "netns", "pcap"])
    sub.add_parser("interfaces")
    w = sub.add_parser("wizard")
    w.add_argument("--reset", action="store_true", help="ask again instead of using the saved settings")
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
    for stream in (sys.stdout, sys.stderr):       # Windows consoles: never crash on ✔ or emoji
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if a.cmd == "interfaces":
        return _interfaces()
    if a.cmd == "wizard":
        return _wizard(a)
    if a.cmd == "doctor":
        if _pcap(a):
            return _pcap_doctor(a.iface)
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
        if not sys.platform.startswith("linux"):
            print("nothing to clean up: on this system lab devices only live while the lab runs")
            return 0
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
        if not _pcap(a) and os.geteuid() != 0:
            print("ehs-sim needs root (it creates network namespaces). Try: sudo ehs-sim ...", file=sys.stderr)
            return 2
        netns.raise_nofile()
        return asyncio.run(_serve(a))
    ap.print_help()
    return 0


def _pcap(a):
    b = getattr(a, "backend", "auto")
    return b == "pcap" or (b == "auto" and not sys.platform.startswith("linux"))


def _interfaces():
    from . import userstack
    try:
        devs = userstack.list_interfaces()
    except OSError as e:
        print(e)
        return 2
    for d in devs:
        if d["loopback"]:
            continue
        print(f"  [{d['index']:>2}] {d['description'] or d['name']}")
        print(f"       {', '.join(d['ips']) or 'no IPv4 address'}   {d['name']}")
    return 0


def _pcap_doctor(iface):
    from . import userstack
    bad = 0

    def line(ok, msg):
        nonlocal bad
        print(("  ✔ " if ok else "  ✘ ") + msg)
        bad += not ok
    line(sys.version_info >= (3, 11), f"Python {sys.version.split()[0]} (3.11 or newer needed)")
    try:
        userstack.lib()
        line(True, "packet driver found (" + ("Npcap" if sys.platform == "win32" else "libpcap") + ")")
    except OSError as e:
        line(False, str(e))
        return 1
    if sys.platform == "win32":
        try:
            import ctypes
            admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            admin = False
        line(True, "running as administrator" if admin else
             "not administrator — fine unless Npcap was installed “restricted to administrators”")
    if iface:
        try:
            d = userstack.find_interface(iface)
            line(True, f"adapter: {d['description'] or d['name']} ({', '.join(d['ips']) or 'no IPv4'})")
            wl = any(w in (d["description"] + d["name"]).lower() for w in ("wi-fi", "wifi", "wireless", "802.11", "wlan"))
            line(not wl, "wired adapter (Wi-Fi cannot carry the extra MAC addresses — use Ethernet)")
            st = userstack.Stack(iface)
            st.close()
            line(True, "adapter opened in promiscuous mode")
        except OSError as e:
            line(False, str(e))
    else:
        print("  (add --iface <number> to check an adapter; list them with `ehs-sim interfaces`)")
    return 1 if bad else 0


def _wizard(a):
    """Guided start for people who double-clicked “EasyHotSpot Lab.bat”."""
    import json
    import webbrowser
    from . import userstack
    cfg_path = os.path.abspath("ehs-lab.json")
    print("\n  EasyHotSpot Lab — crowd & attack simulator\n  " + "─" * 42)
    try:
        userstack.lib()
    except OSError as e:
        print(f"\n  {e}\n")
        input("  Press Enter to close…")
        return 2
    cfg = {}
    if os.path.exists(cfg_path) and not a.reset:
        try:
            with open(cfg_path) as f:
                cfg = json.load(f)
        except ValueError:
            cfg = {}
        if cfg.get("iface"):
            ans = input(f"\n  Use the saved settings? adapter “{cfg.get('label', cfg['iface'])}”"
                        f"{', box ' + cfg['api'] if cfg.get('api') else ''}  [Y/n] ").strip().lower()
            if ans.startswith("n"):
                cfg = {}
    if not cfg.get("iface"):
        devs = [d for d in userstack.list_interfaces() if not d["loopback"]]
        if not devs:
            print("\n  No network adapters found.")
            input("  Press Enter to close…")
            return 2
        print("\n  Network adapters on this PC:\n")
        for d in devs:
            print(f"   {d['index']:>2}. {d['description'] or d['name']}   ({', '.join(d['ips']) or 'no IPv4 address'})")
        while True:
            pick = input("\n  Which one is cabled to the HOTSPOT side (an access point or its switch)? Number: ").strip()
            try:
                d = userstack.find_interface(pick)
                break
            except OSError as e:
                print(f"  {e}")
        cfg = {"iface": str(d["index"]), "name": d["name"], "label": d["description"] or d["name"]}
        print("\n  Optional — connect to your EasyHotSpot so the lab gets vouchers and sees what Shield sees.")
        api = input("  EasyHotSpot address (e.g. http://192.168.1.10), or Enter to skip: ").strip()
        if api:
            if not api.startswith("http"):
                api = "http://" + api
            cfg["api"] = api.rstrip("/")
            cfg["token"] = input("  Lab token (EasyHotSpot → Lab → External lab → Show token): ").strip()
        with open(cfg_path, "w") as f:
            json.dump(cfg, f, indent=1)
        print(f"  Saved to {cfg_path}")
    ns = argparse.Namespace(iface=cfg.get("name") or cfg["iface"], api=cfg.get("api"), token=cfg.get("token"),
                            codes=None, internet=None, portal=None, reports=os.path.abspath("reports"), seed=None,
                            listen="127.0.0.1:8090", lab_token=None, builtin=False, backend="pcap", cmd="serve",
                            no_dashboard=False)
    print("\n  Starting… the dashboard opens in your browser: http://127.0.0.1:8090/")
    print("  Pick a scenario there and press Start.  Close this window (or press Ctrl+C) to stop.\n")
    try:
        webbrowser.open("http://127.0.0.1:8090/")
    except Exception:
        pass
    try:
        return asyncio.run(_serve(ns))
    except KeyboardInterrupt:
        return 0


async def _serve(a):
    eng = _engine(a)
    try:
        return await _serve_inner(a, eng)
    except asyncio.CancelledError:              # Ctrl+C where signal handlers are not available (Windows)
        t = asyncio.current_task()
        if t is not None and hasattr(t, "uncancel"):
            t.uncancel()
        print("\nStopping — devices are leaving and giving back their addresses…", flush=True)
        eng.stop()
        if eng.task and not eng.task.done():
            await asyncio.wait([eng.task], timeout=120)
        return 0


async def _serve_inner(a, eng):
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
