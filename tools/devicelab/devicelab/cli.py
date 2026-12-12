"""The lab from a terminal (and the entry point of the program)."""
import argparse
import json
import sys
import time

from . import VERSION, bus, zkproto
from .lab import KINDS, Lab


def _console(lab):
    """Type `help` while the lab runs headless."""
    bus.log("lab", "running — type help (or Ctrl+C to stop)")
    while True:
        try:
            line = input()
        except (EOFError, KeyboardInterrupt):
            break
        parts = line.strip().split()
        if not parts:
            continue
        cmd = parts[0].lower()
        try:
            if cmd in ("q", "quit", "exit"):
                break
            if cmd == "help":
                print("list · info N · do N ACTION · punch N PIN [finger|face|card|pin] · traffic SECONDS · save · quit\n"
                      "(N = device number from list)")
            elif cmd == "list":
                for i, d in enumerate(lab.devices, 1):
                    print(f"{i:2}. {d.name:32} {d.label:28} {d.status}")
            elif cmd in ("info", "do", "punch"):
                d = lab.devices[int(parts[1]) - 1]
                if cmd == "info":
                    print("\n".join(d.describe()))
                    print("actions:", ", ".join(a for a, _ in d.actions()))
                elif cmd == "do":
                    d.act(" ".join(parts[2:]))
                else:
                    d.punch(pin=parts[2], method=parts[3] if len(parts) > 3 else None)
            elif cmd == "traffic":
                lab.traffic(int(parts[1]))
            elif cmd == "save":
                print("saved to", lab.save())
            else:
                print("? type help")
        except (IndexError, ValueError, KeyError) as e:
            print("?", e)


def _run(lab, interactive=True):
    bus.subscribe(bus.to_terminal)
    lab.start_all()
    for d in lab.devices:
        for line in d.describe():
            bus.log(d.name, line)
    try:
        if interactive and sys.stdin and sys.stdin.isatty():
            _console(lab)
        else:
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        lab.stop_all()


def probe(a):
    """Check a real (or simulated) machine on the network."""
    info = zkproto.probe(a.host, a.port, a.key, timeout=4)
    if not info:
        print(f"No ZKTeco machine answered at {a.host}:{a.port}.")
        return 1
    if info.get("locked"):
        print(f"A machine is at {a.host}:{a.port} but its Comm Key is not {a.key}. Try --key.")
        return 2
    print(json.dumps(info, indent=1, default=str))
    with zkproto.Client(a.host, a.port, a.key) as c:
        users = c.users()
        recs = c.attendance()
        print(f"{len(users)} users: " + ", ".join(f"{u['pin']} {u['name']}" for u in users[:15]))
        for r in recs[-10:]:
            print(f"  {r['at']}  user {r['pin']}  verify {zkproto.VERIFY.get(r['verify'], r['verify'])}  "
                  f"{zkproto.STATES.get(r['state'], r['state'])}")
        if a.live:
            c.live(True)
            print("Waiting for punches (Ctrl+C to stop)…")
            try:
                while True:
                    for e in c.events(5):
                        print(f"  LIVE {e['at']} user {e['pin']} verify {e['verify']} state {e['state']}")
            except KeyboardInterrupt:
                pass
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="ehs-devicelab", description=f"EHS Device Lab {VERSION} — simulated attendance "
                                "machines, door controllers and IoT gateways for testing an EasyHotSpot box.")
    p.add_argument("--config", help="lab file (default: ehs-devicelab.json in your home / AppData folder)")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="open the window (the default)")
    r = sub.add_parser("run", help="run the saved lab without a window")
    d = sub.add_parser("demo", help="one of everything, without a window")
    z = sub.add_parser("zk", help="just attendance machines, without a window")
    for x in (r, d, z):
        x.add_argument("--box", help="the box's address (e.g. 192.168.10.1)")
        x.add_argument("--zk-port", type=int, help="the box's port for attendance machines (8081)")
        x.add_argument("--mqtt", help="MQTT host[:port] (default: the box)")
        x.add_argument("--mqtt-user")
        x.add_argument("--mqtt-pass")
        x.add_argument("--hook", help="webhook token of the box's Webhook gateway")
        x.add_argument("--traffic", type=int, help="something happens every N seconds")
        x.add_argument("--advertise", help="the address the box should use to reach this computer")
    z.add_argument("--count", type=int, default=1, help="how many machines")
    z.add_argument("--model", default="MB460", choices=sorted(KINDS["zk"].models))
    z.add_argument("--sn", help="serial number (first machine)")
    z.add_argument("--mode", default="both", choices=["push", "lan", "both"])
    z.add_argument("--lan-port", type=int, default=4370)
    z.add_argument("--comm-key", type=int, default=0)
    b = sub.add_parser("broker", help="just an MQTT broker")
    b.add_argument("--port", type=int, default=1883)
    b.add_argument("--user", default="")
    b.add_argument("--password", default="")
    pr = sub.add_parser("probe", help="check a REAL ZKTeco machine on the network (info, staff, last punches)")
    pr.add_argument("host")
    pr.add_argument("--port", type=int, default=4370)
    pr.add_argument("--key", type=int, default=0, help="Comm Key set on the machine")
    pr.add_argument("--live", action="store_true", help="then show punches as they happen")
    sub.add_parser("models", help="list the simulated models")
    a = p.parse_args(argv)

    if a.cmd == "models":
        for k, cls in KINDS.items():
            print(f"{cls.label} ({k}):")
            for m, spec in cls.models.items():
                print(f"   {m:22} {spec.get('label', '')}")
        return 0
    if a.cmd == "probe":
        return probe(a)
    if a.cmd == "broker":
        lab = Lab()
        lab.add("broker", port=a.port, user=a.user, password=a.password)
        return _run(lab)
    if a.cmd in ("run", "demo", "zk"):
        lab = Lab.load(a.config) if a.cmd == "run" else Lab()
        s = lab.settings
        for k, v in (("box", a.box), ("zk_port", a.zk_port), ("mqtt_user", a.mqtt_user), ("mqtt_pass", a.mqtt_pass),
                     ("hook_token", a.hook), ("traffic", a.traffic), ("advertise", a.advertise)):
            if v is not None:
                s[k] = v
        if a.mqtt:
            h, _, port = a.mqtt.partition(":")
            s["mqtt_host"], s["mqtt_port"] = h, int(port or 1883)
        if a.cmd == "demo":
            lab.demo()
        elif a.cmd == "zk":
            for i in range(a.count):
                lab.add("zk", model=a.model, mode=a.mode, lan_port=a.lan_port + i, comm_key=a.comm_key,
                        **({"sn": a.sn} if a.sn and i == 0 else {}))
        return _run(lab)
    # the window
    try:
        from .gui import App
    except Exception as e:          # no tkinter / no display
        print(f"No window available ({e}). Use: ehs-devicelab demo --box <address>  (or --help)")
        return 1
    try:
        App(a.config).run()
    except Exception as e:
        if "display" in str(e).lower():
            print(f"No display ({e}). Use: ehs-devicelab demo --box <address>  (or --help)")
            return 1
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
