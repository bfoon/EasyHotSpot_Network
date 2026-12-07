"""
The lab engine: builds the crowd, releases it on the hotspot, watches both sides and keeps score.
"""
import asyncio
import collections
import json
import logging
import math
import os
import random
import sys
import time
import traceback
import urllib.error
import urllib.request

from . import LAB_OUI, __version__, netns, sink
from .device import Abort, Device
from .people import person
from .personas import MALWARE, PERSONAS
from .scenario import allocate, normalise

log = logging.getLogger("ehs_sim")
STATES = ["waiting", "dhcp", "captive", "login", "paying", "online", "leaving", "left", "failed", "refused"]
JOINING = {"dhcp", "captive", "login", "paying"}
EXPECTED_OPEN = {53, 80, 443, 8880}


class Hist:
    CAP = 20000

    def __init__(self):
        self.vals, self.n, self.total, self.max = [], 0, 0.0, 0.0

    def add(self, v):
        self.n += 1
        self.total += v
        self.max = max(self.max, v)
        if len(self.vals) < self.CAP:
            self.vals.append(v)
        else:
            self.vals[random.randrange(self.CAP)] = v

    def pct(self, p):
        if not self.vals:
            return None
        s = sorted(self.vals)
        return s[min(len(s) - 1, int(math.ceil(p / 100 * len(s))) - 1)]

    def summary(self):
        if not self.n:
            return None
        return {"n": self.n, "mean": round(self.total / self.n, 1), "p50": round(self.pct(50), 1),
                "p95": round(self.pct(95), 1), "p99": round(self.pct(99), 1), "max": round(self.max, 1)}


class APIError(Exception):
    pass


class Engine:
    def __init__(self, iface=None, mode="external", internet="builtin", api=None, token=None, codes=None,
                 data_dir=None, seed=None, portal=None, backend="auto"):
        self.iface, self.mode, self.internet = iface, mode, internet
        if backend == "auto":
            backend = "netns" if sys.platform.startswith("linux") else "pcap"
        self.backend = backend                 # netns: Linux namespaces · pcap: user-space stack (Windows)
        self.stack = None
        self.api_base = (api or "").rstrip("/")
        self.token = token
        self.codes_file = codes
        self.data_dir = data_dir or os.path.abspath("ehs-lab-reports")
        self.portal_base = portal
        self.seed = seed
        self.status = "idle"
        self.phase = "Ready"
        self.task = None
        self.error = ""
        self.last_report = None
        self._reset(None)

    # ================================================================ state
    def _reset(self, sc):
        self.sc = sc
        self.devices = []
        self.by_ip = {}
        self.hists = collections.defaultdict(Hist)
        self.counters = collections.Counter()
        self.failures = collections.Counter()
        self.events = collections.deque(maxlen=500)
        self.series = collections.defaultdict(list)
        self.findings = {}
        self.threats = []
        self.codes, self.code_plan, self.plans = [], {}, {}
        self.shared = {"code": None, "n": 0}
        self.blocked_ips, self.quarantined_ips = set(), set()
        self.server_events = []
        self.vitals = {}
        self.hello = {}
        self.sink_stats = None
        self.sink_servers = []
        self.inet = None
        self.attach = None
        self.t0 = None
        self.started_wall = None
        self.ended = None
        self.bytes_total = 0
        self._bytes_tick = 0
        self.run_id = None
        self.stop_flag = asyncio.Event() if sc else None
        self.next_idx = 1
        self.shaping = collections.defaultdict(list)
        self._macs = set()
        self.session_range = (120, 300)
        self.malware_kinds = None
        self.starve_count, self.flood_conns = 200, 300
        self.dhcp_timeout, self.dhcp_tries = 3.0, 4
        self.pool_size = None
        self.server_sessions = {}
        self.accounting = None

    def elapsed(self):
        return (time.monotonic() - self.t0) if self.t0 else 0.0

    def event(self, dev, msg, level="info"):
        self.events.append({"t": round(self.elapsed(), 1), "dev": dev.idx if dev else None,
                            "who": dev.name if dev else "Lab", "icon": PERSONAS[dev.persona]["icon"] if dev else "🧪",
                            "level": level, "msg": msg})

    def note(self, msg, level="info"):
        self.event(None, msg, level)

    def count(self, key, n=1):
        self.counters[key] += n

    def observe(self, key, v):
        if v is not None:
            self.hists[key].add(float(v))

    def failure(self, reason):
        self.failures[reason[:90]] += 1

    def bytes_in(self, n):
        self.bytes_total += n

    def finding(self, level, title, detail=""):
        if title not in self.findings:
            self.findings[title] = {"level": level, "title": title, "detail": detail, "t": round(self.elapsed())}
            self.note(f"Finding: {title}", "bad" if level == "bad" else "info")

    # =========================================================== targets
    def site_url(self, path, rng):
        if self.internet == "builtin":
            return f"http://198.18.{rng.randint(0, 255)}.{rng.randint(1, 254)}{path}"
        if self.internet == "real":
            n = 100_000
            if "n=" in path:
                n = int(path.split("n=")[1].split("&")[0])
            elif "kb=" in path:
                n = int(path.split("kb=")[1].split("&")[0]) * 1024
            return f"https://speed.cloudflare.com/__down?bytes={n}"
        return self.internet.rstrip("/") + path

    def evil_ip(self, rng):
        return f"198.18.{rng.randint(0, 255)}.{rng.randint(1, 254)}"

    def probe_url(self, host, path):
        if self.internet == "builtin":
            return f"http://198.18.{random.randint(0, 255)}.{random.randint(1, 254)}{path}", {"Host": host}
        if self.internet == "real":
            return f"http://{host}{path}", {}
        return self.internet.rstrip("/") + path, {"Host": host}

    def static_hosts(self, lease):
        return {}

    # ============================================================ vouchers
    def take_code(self, dev):
        if dev.access == "shared":
            limit = 1
            if self.shared["code"]:
                limit = (self.code_plan.get(self.shared["code"]) or {}).get("max_devices", 1)
            if self.shared["code"] and self.shared["n"] < limit + 1:
                self.shared["n"] += 1
                return self.shared["code"]
            code = self.codes.pop() if self.codes else None
            self.shared = {"code": code, "n": 1}
            return code
        return self.codes.pop() if self.codes else None

    def pick_plan(self, plan_ids, rng):
        want = (self.sc or {}).get("plan")
        if want:
            for pid in plan_ids:
                if (self.plans.get(pid) or {}).get("name", "").lower() == want.lower():
                    return pid
        return rng.choice(plan_ids)

    def shaping_sample(self, dev, mbps):
        plan = self.code_plan.get(dev.code) if dev.code else None
        if plan and plan.get("down_kbps"):
            limit = plan["down_kbps"] / 1000
            self.observe("shaping_pct", 100 * mbps / limit)
            self.shaping[plan["name"]].append((mbps, limit))

    # ============================================================== threats
    def threat_started(self, dev, t):
        t["wall"] = time.time()
        t["dev"] = dev
        self.threats.append(t)
        self.event(dev, f"starts: {t['label']}", "attack")

    async def check_blocked(self, dev, wait=0):
        end = time.monotonic() + wait
        while True:
            if self.is_ip_blocked(dev):
                dev.mark_blocked("blocked / quarantined by Shield")
                return True
            if time.monotonic() >= end or self.stop_flag.is_set():
                return False
            await asyncio.sleep(2)

    def is_ip_blocked(self, dev):
        return bool(dev.ip) and (dev.ip in self.blocked_ips or dev.ip in self.quarantined_ips)

    def exposure(self, open_ports):
        extra = [p for p in open_ports if p not in EXPECTED_OPEN]
        if extra:
            self.finding("warn", "The box answers on unexpected ports from the hotspot",
                         "Open to customers: " + ", ".join(map(str, extra)))
        else:
            self.finding("good", "Gateway exposes only portal, DNS and DHCP to customers",
                         "Port scan found: " + (", ".join(map(str, open_ports)) or "nothing"))

    def starved(self, taken):
        if taken >= 50:
            self.finding("bad", "One device can drain the DHCP pool",
                         f"A single device took {taken} leases with fake MAC addresses. Real customers arriving "
                         "now would get no address. Consider a larger pool and DHCP snooping / port security on "
                         "your access points.")
        else:
            self.finding("good", "DHCP starvation contained", f"The starver only obtained {taken} leases.")

    async def pick_victim(self, dev, wait=90):
        end = time.monotonic() + wait
        while time.monotonic() < end and not self.stop_flag.is_set():
            pool = [d for d in self.devices if d.state == "online" and d is not dev and d.ip
                    and PERSONAS[d.persona]["kind"] == "user"]
            if pool:
                return dev.rng.choice(pool)
            await asyncio.sleep(2)
        return None

    def register_ip(self, dev):
        self.by_ip[dev.ip] = dev

    # ============================================================== the API
    def _api_sync(self, method, path, body=None, timeout=30):
        if not self.api_base or not self.token:
            raise APIError("no EasyHotSpot API configured")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.api_base + path, data=data, method=method,
                                     headers={"Authorization": f"Token {self.token}",
                                              "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode(errors="replace")
            raise APIError(f"{e.code} {detail}")
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise APIError(str(e))

    async def api(self, method, path, body=None, timeout=30):
        return await asyncio.get_running_loop().run_in_executor(None, self._api_sync, method, path, body, timeout)

    @property
    def has_api(self):
        return bool(self.api_base and self.token)

    # =========================================================== lifecycle
    def start(self, sc):
        if self.status in ("preparing", "running", "stopping"):
            raise RuntimeError("a run is already in progress")
        sc = normalise(sc)
        self._reset(sc)
        self.status, self.phase, self.error = "preparing", "Starting", ""
        self.task = asyncio.ensure_future(self._run(sc))
        return self.task

    def stop(self):
        if self.stop_flag and self.status in ("preparing", "running"):
            self.stop_flag.set()
            self.phase = "Stopping — devices are leaving"

    async def _run(self, sc):
        try:
            await self._prepare(sc)
            if self.stop_flag.is_set():
                raise asyncio.CancelledError
            await self._go(sc)
        except asyncio.CancelledError:
            self.note("run cancelled", "warn")
        except Exception as e:
            self.error = str(e)
            self.status = "error"
            self.phase = f"Error: {e}"
            self.note(f"Run failed: {e}", "bad")
            log.error("run failed\n%s", traceback.format_exc())
        finally:
            await self._teardown()

    async def _prepare(self, sc):
        self.session_range = sc["session_s"]
        opt = sc.get("options") or {}
        self.malware_kinds = [m for m in opt.get("malware", []) if m in MALWARE] or None
        self.starve_count = int(opt.get("starve_count", 200))
        self.flood_conns = int(opt.get("flood_conns", 300))
        self.dhcp_timeout = float(opt.get("dhcp_timeout", 3))
        self.dhcp_tries = int(opt.get("dhcp_tries", 4))
        rng = random.Random(self.seed)
        self.phase = "Checking the hotspot"
        if self.has_api:
            self.hello = await self.api("GET", "/api/v1/lab/hello/")
            self.plans = {p["id"]: p for p in self.hello.get("plans", [])}
            self.pool_size = self.hello.get("pool_size")
            if self.mode == "builtin" and not self.iface and self.hello.get("hotspot_ifaces"):
                self.iface = self.hello["hotspot_ifaces"][0]      # (the box's own names mean nothing elsewhere)
        if not self.iface:
            raise RuntimeError("no interface: pass --iface (the NIC or bridge on the hotspot side)")
        if self.backend == "pcap":
            if self.mode == "builtin":
                raise RuntimeError("the built-in lab uses network namespaces, not the pcap backend")
            from . import userstack
            try:
                self.stack = userstack.Stack(self.iface)
            except OSError as e:
                raise RuntimeError(str(e))
            self.stack.start()
            self.iface_label = self.stack.dev["description"] or self.stack.dev["name"]
            self.note(f"Using adapter {self.iface_label} ({', '.join(self.stack.dev['ips']) or 'no IPv4 address'}) "
                      "— every device is a virtual NIC in this process")
        else:
            await self._prepare_netns()
        await self._prepare_crowd(sc, rng)

    async def _prepare_netns(self):
        problems = [m for ok, m in netns.doctor(self.iface) if not ok]
        if problems:
            raise RuntimeError("; ".join(problems))
        await netns.cleanup_all()
        self.attach = netns.Attach(self.iface)
        if self.mode == "builtin" and not self.attach.bridge:
            raise RuntimeError(f"the hotspot network is on {self.iface}, which is not a bridge. Lab devices on this "
                               "box can only plug into a bridge (a device cannot reach the box through macvlan on "
                               "its own port). Put the hotspot port in a bridge (Network → Bridges) or run an "
                               "external lab from another machine.")
        if not self.attach.bridge:
            await netns.ip("link", "set", self.iface, "up", check=False)     # macvlan needs its parent up
            for _ in range(20):
                if netns.link_state(self.iface)[1]:
                    break
                await asyncio.sleep(0.5)

    async def _prepare_crowd(self, sc, rng):
        # --- who is coming
        counts = allocate(sc["mix"], sc["devices"])
        unknown = [k for k in counts if k not in PERSONAS]
        if unknown:
            raise RuntimeError("unknown persona(s): " + ", ".join(unknown))
        plan = []
        for key, n in counts.items():
            plan += [key] * n
        rng.shuffle(plan)
        for key in plan:
            self._new_device(key, rng)

        # --- adapt to what this hotspot offers (never switch anything on for the test)
        if self.hello:
            if "sandbox" not in (self.hello.get("gateways") or []) and any(d.access == "buy" for d in self.devices):
                for d in self.devices:
                    if d.access == "buy":
                        d.access = "voucher"
                self.note("No Sandbox payment gateway is enabled, so “buyers” use vouchers instead. Enable the "
                          "Sandbox gateway (Payment gateways) only on a test box to exercise mobile-money buying.", "warn")
            if not self.hello.get("trial_enabled") and any(d.access == "trial" for d in self.devices):
                for d in self.devices:
                    if d.access == "trial":
                        d.access = "voucher"
                self.note("Free trial is off on this hotspot: trial users use vouchers instead.", "warn")
            if not self.hello.get("plans"):
                raise RuntimeError("this hotspot has no active plan — create one (Hotspot → Plans) first")

        # --- vouchers for the customers that bring one
        need = sum(1 for d in self.devices if d.access in ("voucher", "typo"))
        sharers = sum(1 for d in self.devices if d.access == "shared")
        need += max(1, sharers // 2) if sharers else 0
        self.phase = f"Getting {need} vouchers"
        if need:
            await self._get_codes(need, sc)

        # --- the fake internet
        if self.internet == "builtin" and not sys.platform.startswith("linux"):
            raise RuntimeError("the lab's own internet only exists on Linux — use --internet real, or the address "
                               "of an `ehs-sim sink` on the WAN side")
        if self.internet == "builtin":
            self.phase = "Building the lab internet"
            self.inet = await netns.create_internet()
            self.sink_servers, self.sink_stats = await sink.start(self.inet)
        if self.has_api:
            try:
                r = await self.api("POST", "/api/v1/lab/start/", {
                    "scenario": sc.get("name"), "key": sc.get("key", ""), "devices": len(self.devices),
                    "mix": counts, "mac_prefix": LAB_OUI, "engine": __version__, "mode": self.mode})
                self.run_id = r.get("run")
            except APIError as e:
                self.note(f"could not register the run with EasyHotSpot: {e}", "warn")

        # --- plug every device in (namespaces are made before the clock starts)
        total = len(self.devices)
        if self.backend == "pcap":
            return
        for i in range(0, total, 200):
            if self.stop_flag.is_set():
                return
            self.phase = f"Plugging in devices {min(total, i + 200)}/{total}"
            part = self.devices[i:i + 200]
            await netns.create_namespaces(self.attach, [(d.idx, d.ns.name, d.mac) for d in part])
        missing = [d for d in self.devices if not os.path.exists(d.ns.path)]
        if missing:
            raise RuntimeError(f"{len(missing)} device namespaces could not be created (see `ehs-sim doctor`)")

    def _new_device(self, key, rng):
        p = PERSONAS[key]
        idx = self.next_idx
        self.next_idx += 1
        while True:              # random like a modern phone's private MAC (sequential MACs cluster in DHCP)
            tail = rng.getrandbits(24)
            if tail not in self._macs:
                self._macs.add(tail)
                break
        mac = f"{LAB_OUI}:{tail >> 16:02x}:{(tail >> 8) & 255:02x}:{tail & 255:02x}"
        net = self.stack.vnic(mac) if self.stack else None
        d = Device(self, idx, key, person(rng), mac, p["access"], random.Random(rng.random()), net=net)
        self.devices.append(d)
        return d

    async def _get_codes(self, need, sc):
        if self.has_api:
            got = []
            while len(got) < need:
                r = await self.api("POST", "/api/v1/lab/vouchers/", {"quantity": min(2000, need - len(got)),
                                                                    "plan": sc.get("plan") or ""}, timeout=120)
                for c in r["codes"]:
                    got.append(c)
                    self.code_plan[c] = r["plan"]
            self.codes = got
            self.note(f"EasyHotSpot issued {len(got)} lab vouchers on plan “{r['plan']['name']}” "
                      f"({r['plan']['down_kbps']} kbps down, {r['plan']['max_devices']} device(s) per code)")
            return
        if self.codes_file:
            with open(self.codes_file) as f:
                self.codes = [line.strip() for line in f if line.strip()]
            if len(self.codes) < need:
                self.note(f"only {len(self.codes)} codes in {self.codes_file} for {need} customers", "warn")
            return
        for d in self.devices:                     # no API, no codes: everybody buys
            if d.access in ("voucher", "typo", "shared"):
                d.access = "buy"
        self.note("No EasyHotSpot API token and no codes file — every customer buys a voucher on the portal", "warn")

    async def _go(self, sc):
        self.status, self.phase = "running", "Customers arriving"
        self.t0 = time.monotonic()
        self.started_wall = time.time()
        self.note(f"Scenario “{sc['name']}”: {len(self.devices)} devices, arrival {sc['arrival']} over "
                  f"{int(sc['ramp_s'])}s, test length {int(sc['duration_s'])}s")
        offsets = self._arrivals(len(self.devices), sc)
        for d, off in zip(self.devices, offsets):
            d.task = asyncio.ensure_future(self._life(d, off))
        mon = asyncio.ensure_future(self._monitor())
        obs = asyncio.ensure_future(self._observer()) if self.has_api else None
        end = self.t0 + sc["duration_s"]
        try:
            while time.monotonic() < end and not self.stop_flag.is_set():
                if all(d.task.done() for d in self.devices) and self.elapsed() > 5:
                    self.note("every device has finished")
                    break
                await asyncio.sleep(0.5)
            self.status, self.phase = "stopping", "Wrapping up: devices leave and release their addresses"
            pending = [d.task for d in self.devices if d.task and not d.task.done()]
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            sem = asyncio.Semaphore(100)

            async def bye(d):
                async with sem:
                    if d.lease and d.state not in ("left",):
                        await d.leave(logout=False)
            await asyncio.gather(*(bye(d) for d in self.devices), return_exceptions=True)
            self.ended = time.monotonic()
            if self.has_api:
                self.phase = "Collecting EasyHotSpot's view"
                await self._observe_once()
        finally:
            mon.cancel()
            if obs:
                obs.cancel()
        self._conclude()
        self.phase = "Writing the report"
        await self._finish_report()
        self.status = "done"
        self.phase = "Finished"

    def _arrivals(self, n, sc):
        ramp = max(0.0, sc["ramp_s"])
        rng = random.Random(self.seed)
        kind = sc.get("arrival", "ramp")
        if kind == "burst":
            offs = sorted(rng.uniform(0, max(1.0, min(ramp, 120))) for _ in range(n))
        elif kind == "poisson":
            mean = ramp / max(1, n)
            t, offs = 0.0, []
            for _ in range(n):
                offs.append(t)
                t += rng.expovariate(1 / mean) if mean > 0 else 0
        elif kind == "waves":
            offs = sorted(rng.choice([0, ramp / 2, ramp]) + rng.uniform(0, 15) for _ in range(n))
        else:
            offs = [ramp * i / max(1, n) for i in range(n)]
        return offs

    async def _life(self, dev, delay):
        try:
            await asyncio.sleep(delay)
            if self.stop_flag.is_set():
                return
            await dev.join()
            p = PERSONAS[dev.persona]
            if p["kind"] != "attacker" and dev.access != "none":
                try:
                    await dev.get_online()
                except Abort as e:
                    if dev.access == "shared" and "already in use" in str(e):
                        dev.state = "refused"
                        self.failures[str(e)[:90]] -= 1
                        if self.failures[str(e)[:90]] <= 0:
                            del self.failures[str(e)[:90]]
                        self.counters["fail:Login rejected"] -= 1
                        self.count("share_refused")
                        self.event(dev, "refused: code already used by the maximum number of devices (expected)",
                                   "shield")
                        return
                    raise
            await p["run"](dev)
            if dev.state not in ("left", "failed"):
                await dev.leave()
        except Abort:
            pass
        except asyncio.CancelledError:
            raise
        except Exception as e:
            dev.state = "failed"
            dev.fail_reason = f"simulator error: {e}"
            self.failure("Simulator error: " + e.__class__.__name__)
            self.event(dev, f"simulator error: {e!r}", "bad")
            log.warning("device %s crashed\n%s", dev.idx, traceback.format_exc())

    async def inject(self, key, n=1):
        if self.status != "running":
            raise RuntimeError("start a run first")
        if key not in PERSONAS:
            raise RuntimeError(f"unknown persona {key}")
        n = max(1, min(int(n), 2000))
        rng = random.Random()
        new = [self._new_device(key, rng) for _ in range(n)]
        needs = sum(1 for d in new if d.access in ("voucher", "typo", "shared"))
        if needs > len(self.codes):
            try:
                await self._get_codes(needs - len(self.codes) + 5, self.sc)
            except Exception as e:
                self.note(f"could not get more vouchers: {e}", "warn")
        if self.backend != "pcap":
            await netns.create_namespaces(self.attach, [(d.idx, d.ns.name, d.mac) for d in new])
        for i, d in enumerate(new):
            d.task = asyncio.ensure_future(self._life(d, i * min(10.0, 30.0 / n)))
        self.note(f"+{n} × {PERSONAS[key]['label']} joining now")
        return n

    async def _teardown(self):
        for s in self.sink_servers:
            s.close()
        names = [d.ns.name for d in self.devices] if self.backend != "pcap" else []
        for d in self.devices:
            d.ns.close()
        if self.stack:
            self.stack.close()
            self.stack = None
        if names:
            try:
                await netns.destroy_namespaces(names)
            except Exception:
                pass
        if self.inet is not None:
            self.inet.close()
            await netns.destroy_internet()
        if self.status not in ("done", "error"):
            self.status = "done" if self.t0 else "idle"
            self.phase = "Stopped"

    # ============================================================ watching
    async def _monitor(self):
        last = {"fail": 0, "ok": 0}
        while True:
            await asyncio.sleep(1)
            st = collections.Counter(d.state for d in self.devices)
            s = self.series
            s["t"].append(round(self.elapsed()))
            s["online"].append(st["online"])
            s["joining"].append(sum(st[k] for k in JOINING))
            s["failed"].append(st["failed"])
            s["blocked"].append(sum(1 for d in self.devices if d.blocked))
            s["mbps"].append(round((self.bytes_total - self._bytes_tick) * 8 / 1e6, 2))
            self._bytes_tick = self.bytes_total
            fails = sum(self.failures.values())
            oks = self.counters["online_total"]
            s["errors_s"].append(fails - last["fail"])
            s["online_s"].append(oks - last["ok"])
            last = {"fail": fails, "ok": oks}
            s["cpu"].append(self.vitals.get("cpu_pct"))
            s["box_sessions"].append(self.vitals.get("sessions_active"))
            for k in s:
                if len(s[k]) > 7200:
                    del s[k][:len(s[k]) - 7200]
            self._live_findings(st)

    def dhcp_trouble(self, dev, why):
        """First DHCP failure of a run: say exactly what is wrong, once."""
        if getattr(self, "_dhcp_diag", False):
            return
        self._dhcp_diag = True
        tips = []
        if self.backend == "pcap":
            tips = ["use the Ethernet adapter that is cabled to the hotspot side (Wi-Fi adapters cannot send for "
                    "other MAC addresses)",
                    "on a VM, allow extra MAC addresses / promiscuous mode on that adapter",
                    "Windows: Npcap must be installed and the lab started as administrator if Npcap is "
                    "restricted to administrators"]
        elif self.attach and not self.attach.bridge:
            oper, carrier = netns.link_state(self.iface)
            if not carrier:
                tips.append(f"{self.iface} has no link (operstate {oper}): plug it into the hotspot side / connect "
                            "the VM's network adapter")
            tips.append("on a VM, allow extra MAC addresses on this adapter — VirtualBox: Promiscuous Mode “Allow "
                        "All”; VMware/ESXi: Promiscuous mode, MAC changes and Forged transmits “Accept”; Hyper-V: "
                        "“Enable MAC address spoofing”; Proxmox/KVM bridges work as is")
            tips.append(f"check {self.iface} is cabled to an access-point / switch port of the hotspot network, "
                        "not the LAN or the WAN")
        else:
            port = self.attach.host_if(dev.idx) if self.attach else ""
            st = netns.port_state(port)
            if st and st != "forwarding":
                tips.append(f"the bridge port {port} is {st} (spanning tree): turn STP off on {self.iface}")
            oper, carrier = netns.link_state(self.iface)
            tips.append(f"{self.iface} is {oper}; the box's DHCP server must be serving {self.iface}")
        if "pool full" in why:
            size = f" ({self.pool_size} addresses)" if self.pool_size else ""
            tips = [f"the address pool{size} is used up: enlarge the hotspot network or shorten the lease time"]
        self.finding("bad", "Devices could not get an IP address", why + ". " + "; ".join(tips) + ".")

    def _live_findings(self, st):
        if (self.vitals.get("cpu_pct") or 0) >= 95:
            self.finding("warn", "The box ran out of CPU", f"CPU at {self.vitals['cpu_pct']}% during the test.")

    async def _observer(self):
        while True:
            try:
                await self._observe_once()
            except Exception as e:
                self.vitals["error"] = str(e)[:120]
            await asyncio.sleep(3)

    async def _observe_once(self):
        since = int(self.started_wall or time.time())
        local_now = time.time()
        r = await self.api("GET", f"/api/v1/lab/observe/?since={since}", timeout=20)
        offset = (r.get("now") or local_now) - local_now
        self.vitals = r.get("vitals") or {}
        self.blocked_ips = set(r.get("blocked") or [])
        self.quarantined_ips = set(r.get("quarantined") or [])
        self.server_sessions = r.get("sessions") or {}
        evs = r.get("events") or []
        self.server_events = evs
        for ev in evs:
            dev = self.by_ip.get(ev.get("ip"))
            if not dev:
                continue
            t_ev = (ev.get("t") or 0) - offset
            for t in dev.threats:
                if t["detected"] is None and t_ev >= t["wall"] - 2:
                    t["detected"] = max(0.0, t_ev - t["wall"])
                    t["signature"] = ev.get("signature", "")
                    self.event(dev, f"Shield detected it after {t['detected']:.0f}s: {t['signature']}", "shield")
            if not dev.threats and PERSONAS[dev.persona]["kind"] == "user" and ev.get("severity", 5) <= 3:
                if not getattr(dev, "_fp_noted", False):
                    dev._fp_noted = True
                    self.count("false_alarms")
                    self.event(dev, f"normal customer flagged: {ev.get('signature')}", "warn")
        for d in self.devices:
            if d.ip and not d.blocked and (d.ip in self.blocked_ips or d.ip in self.quarantined_ips):
                d.mark_blocked("blocked / quarantined by Shield")
                if PERSONAS[d.persona]["kind"] == "user":
                    self.count("false_blocks")

    # ============================================================ results
    def _conclude(self):
        devs = self.devices
        users = [d for d in devs if PERSONAS[d.persona]["kind"] == "user"]
        ok = [d for d in users if d.online_at]
        tried = [d for d in users if d.state != "waiting"]
        if tried:
            rate = 100 * len(ok) / len(tried)
            if rate >= 99:
                self.finding("good", "Customers got online", f"{len(ok)} of {len(tried)} customers ({rate:.1f}%).")
            elif rate >= 90:
                self.finding("warn", "Some customers could not get online",
                             f"{len(tried) - len(ok)} of {len(tried)} failed ({100 - rate:.1f}%).")
            else:
                self.finding("bad", "Many customers could not get online",
                             f"Only {len(ok)} of {len(tried)} made it ({rate:.1f}%). See the failure reasons.")
        h = self.hists.get("internet_ms")
        if h and h.n:
            p95 = h.pct(95) / 1000
            if p95 > 20:
                self.finding("bad", "Getting online is slow under load",
                             f"95% of customers needed up to {p95:.1f}s from joining Wi-Fi to internet.")
            elif p95 > 8:
                self.finding("warn", "Getting online slows down under load", f"95th percentile {p95:.1f}s.")
        h = self.hists.get("login_ms")
        if h and h.n and h.pct(95) > 3000:
            self.finding("warn", "The portal is slow to log customers in",
                         f"Login p95 {h.pct(95) / 1000:.1f}s. More web workers or a faster disk help.")
        h = self.hists.get("shaping_pct")
        if h and h.n >= 5:
            med = h.pct(50)
            if med > 130:
                self.finding("bad", "Speed limits are not enforced",
                             f"Customers got {med:.0f}% of their plan speed (median).")
            elif med < 50 and self.internet == "builtin":
                self.finding("warn", "Customers get much less than their plan speed",
                             f"Median {med:.0f}% of the plan speed: the box or its uplink is the bottleneck.")
            else:
                self.finding("good", "Speed limits hold", f"Median {med:.0f}% of the plan speed.")
        typos = [d for d in devs if d.persona == "typo"]
        if any(d.blocked for d in typos):
            self.finding("bad", "Honest typos get customers locked out",
                         "A customer who mistyped a code once or twice was blocked.")
        fb = self.counters["false_blocks"]
        if fb:
            self.finding("bad", "Normal customers were blocked", f"{fb} customer(s) with no bad traffic were blocked.")
        caught = {}
        for t in self.threats:
            caught.setdefault(t["kind"], []).append(t)
        silent = [k for k, ts in caught.items() if all(t["detected"] is None and t["blocked"] is None for t in ts)
                  and k not in ("spoof", "starve", "web", "ssh", "flood", "scan")]
        if silent and self.has_api:
            self.finding("warn", "Some attacks went unnoticed",
                         "No alert for: " + ", ".join(sorted(silent)) + ". Check that Shield (IDS/IPS) is on.")
        sharers = [d for d in devs if d.access == "shared"]
        if sharers and not self.counters["share_refused"] and len(sharers) > 2:
            self.finding("warn", "The devices-per-code limit did not refuse anyone",
                         "Code sharers beyond the plan's device limit still got online.")
        self._accounting_check()

    def _accounting_check(self):
        if not (self.sink_stats and getattr(self, "server_sessions", None)):
            return
        pairs = []
        for ip, served in self.sink_stats.by_ip.items():
            s = self.server_sessions.get(ip)
            if s and served > 2_000_000:
                pairs.append((served, s.get("bytes_down", 0)))
        if len(pairs) >= 3:
            served = sum(p[0] for p in pairs)
            counted = sum(p[1] for p in pairs)
            pct = 100 * counted / served if served else 0
            self.accounting = {"devices": len(pairs), "served": served, "counted": counted, "pct": round(pct, 1)}
            if 85 <= pct <= 115:
                self.finding("good", "Data accounting matches", f"EasyHotSpot counted {pct:.0f}% of the bytes "
                                                                 "the lab internet sent.")
            elif pct < 85:
                self.finding("info", "Data accounting lags", f"EasyHotSpot had counted {pct:.0f}% of the bytes "
                             "at the end (the minute tick may not have run yet for the last bytes).")
            else:
                self.finding("warn", "Data accounting over-counts", f"{pct:.0f}% of the bytes actually sent.")

    def scorecard(self):
        rows = []
        for t in self.threats:
            d = t["dev"]
            outcome = "blocked" if t.get("blocked") is not None or d.blocked else (
                "detected" if t.get("detected") is not None else "unnoticed")
            if t["kind"] == "spoof":
                outcome = "prevented" if t.get("blocked") is not None else (
                    "succeeded" if "GOT INTERNET" in t.get("note", "") else "inconclusive")
            if t["kind"] == "flood":
                outcome = "limited" if t.get("refused") else ("blocked" if d.blocked else "not limited")
            if t["kind"] in ("ssh",) and "not reachable" in t.get("note", ""):
                outcome = "prevented"
            if t["kind"] == "scan" and t.get("detected") is None:
                outcome = "logged" if not self.has_api else "unnoticed"
            if t["kind"] == "web" and t.get("note", "").startswith("0 server errors, 0 leaks"):
                outcome = "withstood" if t.get("detected") is None else outcome
            if t["kind"] == "starve" and "grabbed" in t.get("note", ""):
                n = int(t["note"].split()[1])
                outcome = "contained" if n < 50 else "succeeded"
            rows.append({"device": d.name, "idx": d.idx, "persona": d.persona, "icon": PERSONAS[d.persona]["icon"],
                         "ip": d.ip, "attack": t["label"], "kind": t["kind"],
                         "detected_s": None if t.get("detected") is None else round(t["detected"], 1),
                         "blocked_s": None if t.get("blocked") is None else round(t["blocked"], 1),
                         "signature": t.get("signature", ""), "note": t.get("note", ""), "outcome": outcome,
                         "at": round(t["started"] - self.t0, 1) if self.t0 else 0})
        return rows

    def persona_table(self):
        out = []
        groups = collections.defaultdict(list)
        for d in self.devices:
            groups[d.persona].append(d)
        for key, ds in groups.items():
            p = PERSONAS[key]
            online = [d for d in ds if d.online_at]
            ttis = sorted((d.online_at - d.arrive_at) for d in online)
            out.append({"key": key, "label": p["label"], "icon": p["icon"], "kind": p["kind"], "devices": len(ds),
                        "online": len(online), "failed": sum(1 for d in ds if d.state == "failed"),
                        "blocked": sum(1 for d in ds if d.blocked),
                        "refused": sum(1 for d in ds if d.state == "refused"),
                        "mb": round(sum(d.bytes for d in ds) / 1e6, 1),
                        "tti_p50": round(ttis[len(ttis) // 2], 1) if ttis else None})
        return sorted(out, key=lambda r: (["user", "infected", "attacker"].index(r["kind"]), -r["devices"]))

    def kpis(self):
        g = lambda k: self.hists[k].summary() if k in self.hists else None
        users = [d for d in self.devices if PERSONAS[d.persona]["kind"] == "user" and d.state != "waiting"]
        ok = sum(1 for d in users if d.online_at)
        return {"dhcp_ms": g("dhcp_ms"), "redirect_ms": g("redirect_ms"), "portal_ms": g("portal_ms"),
                "login_ms": g("login_ms"), "pay_ms": g("pay_ms"), "internet_ms": g("internet_ms"),
                "page_ttfb_ms": g("page_ttfb_ms"), "game_rtt_ms": g("game_rtt_ms"), "stream_mbps": g("stream_mbps"),
                "download_mbps": g("download_mbps"), "shaping_pct": g("shaping_pct"), "roam_ms": g("roam_ms"),
                "captive_api_ms": g("captive_api_ms"), "status_ms": g("status_ms"),
                "success_pct": round(100 * ok / len(users), 1) if users else None,
                "peak_online": max(self.series["online"] or [0]),
                "peak_mbps": max(self.series["mbps"] or [0]),
                "total_gb": round(self.bytes_total / 1e9, 3)}

    def state(self, full=False):
        st = collections.Counter(d.state for d in self.devices)
        dur = (self.sc or {}).get("duration_s", 0)
        out = {"version": __version__, "status": self.status, "phase": self.phase, "error": self.error,
               "mode": self.mode, "internet": self.internet, "iface": self.iface,
               "scenario": {k: (self.sc or {}).get(k) for k in ("key", "name", "icon", "description", "devices",
                                                                 "arrival", "ramp", "duration", "session", "mix")},
               "elapsed": round(self.elapsed(), 1), "duration": dur, "run_id": self.run_id,
               "totals": {"devices": len(self.devices), "states": dict(st),
                          "joining": sum(st[k] for k in JOINING), "online": st["online"],
                          "blocked": sum(1 for d in self.devices if d.blocked)},
               "kpis": self.kpis(), "counters": dict(self.counters), "failures": dict(self.failures.most_common(12)),
               "findings": sorted(self.findings.values(), key=lambda f: ["bad", "warn", "info", "good"].index(f["level"])),
               "threats": self.scorecard(), "personas": self.persona_table(), "vitals": self.vitals,
               "events": list(self.events)[-(500 if full else 80):], "has_api": self.has_api,
               "pool_size": self.pool_size, "accounting": self.accounting, "funnel": self.funnel(),
               "grade": self.grade(), "shaping": self.shaping_table(),
               "sink": self.sink_stats.snapshot() if self.sink_stats else None,
               "last_report": self.last_report}
        n = len(self.series["t"])
        step = max(1, n // 600) if not full else 1
        out["series"] = {k: v[::step] for k, v in self.series.items()}
        return out

    def funnel(self):
        users = [d for d in self.devices if PERSONAS[d.persona]["kind"] != "attacker"]
        return [["Arrived", sum(1 for d in users if d.arrive_at)],
                ["Got an IP address", sum(1 for d in users if d.ip)],
                ["Found the portal", sum(1 for d in users if getattr(d, "portal", None) or d.online_at)],
                ["Online", sum(1 for d in users if d.online_at)]]

    def shaping_table(self):
        out = []
        for name, xs in self.shaping.items():
            got = sorted(m for m, _ in xs)
            out.append({"plan": name, "limit_mbps": round(xs[0][1], 2), "samples": len(xs),
                        "median_mbps": round(got[len(got) // 2], 2), "p95_mbps": round(got[int(len(got) * .95) - 1 if len(got) > 1 else 0], 2)})
        return out

    def grade(self):
        if not self.t0:
            return None
        score = 100.0
        k = self.kpis()
        if k["success_pct"] is not None:
            score -= (100 - k["success_pct"]) * 2
        for f in self.findings.values():
            score -= {"bad": 15, "warn": 5}.get(f["level"], 0)
        tti = (k.get("internet_ms") or {}).get("p95")
        if tti:
            score -= 15 if tti > 20000 else 5 if tti > 8000 else 0
        score = max(0, min(100, score))
        letter = "A" if score >= 90 else "B" if score >= 80 else "C" if score >= 70 else "D" if score >= 60 else "F"
        return {"score": round(score), "letter": letter}

    def grid(self):
        codes = {s: i for i, s in enumerate(STATES)}
        keys = list(PERSONAS)
        return {"states": STATES, "personas": [[k, PERSONAS[k]["icon"], PERSONAS[k]["kind"]] for k in keys],
                "d": [[d.idx, codes.get(d.state, 0), keys.index(d.persona), 1 if d.blocked else 0]
                      for d in self.devices]}

    def device_detail(self, idx):
        d = next((x for x in self.devices if x.idx == idx), None)
        if not d:
            return None
        return {"idx": d.idx, "name": d.name, "persona": PERSONAS[d.persona]["label"], "mac": d.mac, "ip": d.ip,
                "state": d.state, "code": d.code, "fail": d.fail_reason, "blocked": d.blocked,
                "mb": round(d.bytes / 1e6, 2), "ua": d.ua,
                "online_after": round(d.online_at - d.arrive_at, 1) if d.online_at else None,
                "threats": [{k: v for k, v in t.items() if k not in ("dev",)} for t in d.threats],
                "log": [e for e in self.events if e["dev"] == d.idx][-20:]}

    async def _finish_report(self):
        from . import report
        os.makedirs(self.data_dir, exist_ok=True)
        st = self.state(full=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        base = os.path.join(self.data_dir, f"lab-{stamp}-{(self.sc.get('key') or 'custom')}")
        html = report.render(st)
        with open(base + ".html", "w") as f:
            f.write(html)
        slim = {k: v for k, v in st.items() if k != "events"}
        with open(base + ".json", "w") as f:
            json.dump(slim, f, default=str)
        self.last_report = base + ".html"
        self.note(f"Report saved: {base}.html")
        if self.has_api and self.run_id:
            try:
                await self.api("POST", "/api/v1/lab/finish/", {"run": self.run_id, "summary": slim, "report": html},
                               timeout=60)
            except APIError as e:
                self.note(f"could not hand the report to EasyHotSpot: {e}", "warn")
