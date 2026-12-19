"""
WAN health monitor — runs inside the root agent so failover happens in seconds
even if the web app or database is down.

Probes each WAN out of its own interface; a WAN is DOWN after `fail_count`
consecutive failed rounds and UP again after `ok_count` good ones (hysteresis,
so a flapping LTE link does not bounce users around).  On a state change the
mangle map and default route are re-rendered from the last applied config.
"""
import json
import shlex
from concurrent.futures import ThreadPoolExecutor
import logging
import os
import re
import threading
import time
from pathlib import Path

from engine import nft, routing

log = logging.getLogger("ehs.wanmon")
RTT_RE = re.compile(r"= [\d.]+/([\d.]+)/")
LOSS_RE = re.compile(r"(\d+(?:\.\d+)?)% packet loss")


def probe(runner, iface, targets, count=3):
    iface = shlex.quote(iface)
    targets = [shlex.quote(str(t)) for t in targets]
    results = []
    for t in targets:
        rc, out, _ = runner.run(f"ping -n -q -c {count} -i 0.3 -W 1 -I {iface} {t}", timeout=10)
        loss = float(LOSS_RE.search(out).group(1)) if LOSS_RE.search(out) else 100.0
        rtt = float(RTT_RE.search(out).group(1)) if RTT_RE.search(out) else None
        results.append((loss, rtt))
    if results and all(r[0] >= 100 for r in results):
        for t in targets:   # ICMP blocked? a TCP connect through the same port proves the line works
            rc, out, _ = runner.run(f"curl -s -o /dev/null -m 4 --interface {iface} -w '%{{http_code}} %{{time_connect}}' http://{t}/",
                                    timeout=8)
            code, _, tc = (out or "").strip().partition(" ")
            if code and code != "000":
                try:
                    return {"loss": 0.0, "rtt": round(float(tc) * 1000, 1), "via": "tcp"}
                except ValueError:
                    return {"loss": 0.0, "rtt": None, "via": "tcp"}
    if not results:
        return {"loss": 100.0, "rtt": None}
    best = min(results, key=lambda r: r[0])
    rtts = [r[1] for r in results if r[1] is not None]
    return {"loss": best[0], "rtt": round(sum(rtts) / len(rtts), 1) if rtts else None}


class WanMonitor(threading.Thread):
    def __init__(self, agent, interval=5, events_file="/var/lib/easyhotspot/wan-events.jsonl"):
        super().__init__(daemon=True, name="wanmon")
        self.agent = agent
        self.interval = interval
        self.events_file = Path(events_file)
        self.counters = {}

    def run(self):
        while True:
            try:
                self.tick()
            except Exception:  # pragma: no cover
                log.exception("wan monitor tick failed")
            time.sleep(self.interval)

    def tick(self):
        bundle = self.agent.state.get("last_bundle") or {}
        cfg = (bundle.get("meta") or {}).get("cfg")
        if not cfg or not cfg.get("wans"):
            return
        self.ticks = getattr(self, "ticks", 0) + 1
        if self.ticks % 6 == 1:   # ~every 30 s: follow DHCP gateway/address changes
            with self.agent.held("wan-monitor"):
                for w in cfg["wans"]:
                    w["up"] = self.agent.state.get("wan", {}).get(w["name"], {}).get("up", True)
                for c in routing.refresh_cmds(cfg):
                    self.agent.runner.run(c)
        changed = False
        wan_state = self.agent.state.setdefault("wan", {})
        enabled = [w for w in cfg["wans"] if w.get("enabled", True)]
        if not enabled:
            return
        def check(w):
            targets = (w.get("health") or {}).get("targets") or ["1.1.1.1", "8.8.8.8"]
            try:
                return probe(self.agent.runner, w["iface"], targets)
            except Exception:
                log.exception("WAN probe failed for %s", w["name"])
                return None

        with ThreadPoolExecutor(max_workers=min(8, len(enabled))) as workers:
            results = list(workers.map(check, enabled))
        if self.agent.state.get("last_bundle") is not bundle:
            return
        for w, res in zip(enabled, results):
            if res is None:
                continue
            hc = w.get("health") or {}
            ok = res["loss"] < float(hc.get("max_loss", 60)) and (
                res["rtt"] is None or res["rtt"] < float(hc.get("max_rtt", 1500)))
            st = wan_state.setdefault(w["name"], {"up": True})
            st.update(loss=res["loss"], rtt=res["rtt"], checked=time.time())
            c = self.counters.setdefault(w["name"], {"bad": 0, "good": 0})
            if ok:
                c["good"] += 1
                c["bad"] = 0
            else:
                c["bad"] += 1
                c["good"] = 0
            if st["up"] and c["bad"] >= int(hc.get("fail_count", 3)):
                st["up"], changed = False, True
                self._event(w["name"], "down", res)
            elif not st["up"] and c["good"] >= int(hc.get("ok_count", 3)):
                st["up"], changed = True, True
                self._event(w["name"], "up", res)
        if changed or self.agent.state.get("wan_retry"):
            self.agent.state["wan_retry"] = not self.reroute(cfg, wan_state)
        self.agent._save()

    def reroute(self, cfg, wan_state):
        with self.agent.held("wan-failover"):
            for w in cfg["wans"]:
                w["up"] = wan_state.get(w["name"], {}).get("up", True)
            rc, _, err = self.agent.runner.run("nft -f -", input_text=nft.render(cfg))
            if rc != 0:
                log.error("failover nft reload failed: %s", err)
                return False
            self.agent._restore_clients()
            for c in routing.default_route_cmds(cfg):
                self.agent.runner.run(c)
            # Preserve healthy connections, including when another ISP recovers.
            for w in cfg["wans"]:
                if not w["up"] and w.get("enabled", True) and 0 < int(w["mark"]) <= 255:
                    self.agent.runner.run(f"conntrack -D --mark {int(w['mark'])}/255 2>/dev/null || true")
            return True

    def _event(self, wan, state, res):
        log.warning("WAN %s is %s (loss=%s rtt=%s)", wan, state.upper(), res["loss"], res["rtt"])
        try:
            self.events_file.parent.mkdir(parents=True, exist_ok=True)
            with self.events_file.open("a") as fh:
                fh.write(json.dumps({"wan": wan, "state": state, "time": time.time(), **res}) + "\n")
            os.chmod(self.events_file, 0o666)  # the web worker consumes (truncates) it
        except OSError:
            pass
