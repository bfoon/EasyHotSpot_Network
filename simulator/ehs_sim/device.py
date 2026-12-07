"""One simulated device: joins the Wi-Fi, finds the portal, gets online, then lives out its persona."""
import asyncio
import random
import time
from urllib.parse import urlsplit

from . import dhcp
from .net import Browser, HTTPError, csrf_of, error_of, PLAN_RE, GW_RE
from .netns import NetNS, ip as ipcmd
from .people import PROBES


class Abort(Exception):
    """Stop this device's script (reason already recorded)."""


class Device:
    def __init__(self, engine, idx, persona, person, mac, access, rng):
        self.engine, self.idx, self.persona, self.mac, self.access = engine, idx, persona, mac, access
        self.name, self.os, self.ua, self.hostname = person["name"], person["os"], person["ua"], person["hostname"]
        self.ns = NetNS(f"ehslab-{idx:05d}")
        self.rng = rng
        self.state = "waiting"
        self.lease = None
        self.ip = None
        self.code = None
        self.plan = None
        self.http = None
        self.arrive_at = None
        self.online_at = None
        self.left_at = None
        self.fail_reason = ""
        self.blocked = False
        self.blocked_at = None
        self.notes = []
        self.bytes = 0
        self.threats = []          # [{"kind","started","detected","blocked","signature"}]
        self.task = None
        self.portal = engine.portal_base

    # ------------------------------------------------------------ helpers
    @property
    def tag(self):
        return f"#{self.idx} {self.name}"

    def log(self, msg, level="info"):
        self.engine.event(self, msg, level)

    def fail(self, reason, level="warn"):
        self.fail_reason = reason
        self.state = "failed"
        self.engine.count("fail:" + reason.split(":")[0].strip())
        self.engine.failure(reason)
        self.log(reason, level)
        raise Abort(reason)

    async def sleep(self, a, b=None):
        await asyncio.sleep(a if b is None else self.rng.uniform(a, b))

    def on_bytes(self, n):
        self.bytes += n
        self.engine.bytes_in(n)

    @property
    def gateway(self):
        return self.lease.router if self.lease else None

    def site(self, path="/"):
        return self.engine.site_url(path, self.rng)

    def evil_ip(self):
        return self.engine.evil_ip(self.rng)

    # ------------------------------------------------------------ joining
    async def join(self):
        self.arrive_at = time.monotonic()
        self.state = "dhcp"
        # A phone's DHCP client reads raw frames, so reverse-path filtering never hides the server's answer
        # from it.  Our UDP socket goes through the IP stack: switch the filter off in the device (some
        # distributions set rp_filter=2 for every new namespace).
        self.ns.sysctl({"net.ipv4.conf.all.rp_filter": 0, "net.ipv4.conf.default.rp_filter": 0,
                        "net.ipv4.conf.eth0.rp_filter": 0})
        try:
            self.lease, tries = await dhcp.acquire(self.ns, self.mac, hostname=self.hostname,
                                                   vendor="android-dhcp-14" if self.os == "android" else None,
                                                   tries=self.engine.dhcp_tries, timeout=self.engine.dhcp_timeout)
        except dhcp.DHCPError as e:
            if "NAK" in str(e):
                self.fail(f"DHCP: {e} — the server offered addresses it then refused")
            self.fail("DHCP: no address (pool full or DHCP server overloaded)")
        except OSError as e:
            self.fail(f"DHCP: socket error {e}")
        ms = (time.monotonic() - self.arrive_at) * 1000
        self.engine.observe("dhcp_ms", ms)
        if tries > 1:
            self.engine.count("dhcp_retries", tries - 1)
        self.ip = self.lease.ip
        await ipcmd(batch=[f"addr add {self.ip}/{self.lease.prefix} dev eth0",
                           f"route replace default via {self.lease.router}"], ns=self.ns.name, check=False)
        self.http = Browser(self.ns, self.ua, dns=self.lease.dns[0] if self.lease.dns else self.lease.router,
                            hosts=self.engine.static_hosts(self.lease), local_ip=self.ip)
        self.engine.register_ip(self)

    async def probe(self):
        """The OS connectivity check.  Returns 'online' | 'captive' | 'error'."""
        host, path = PROBES.get(self.os, PROBES["android"])
        url, hdrs = self.engine.probe_url(host, path)
        try:
            r = await self.http.get(url, headers=hdrs, timeout=15)
        except HTTPError as e:
            return "error", str(e)
        ok_body = (r.status == 204) or (r.status == 200 and ("Success" in r.text or "Microsoft Connect Test" in r.text))
        if ok_body:
            return "online", r
        if r.status in (301, 302, 303, 307) and "/portal" in r.location:
            return "captive", r
        return "error", f"probe answered {r.status}"

    async def captive(self):
        self.state = "captive"
        t0 = time.monotonic()
        if self.lease.captive_url:                      # RFC 8908 API (Android 11+, iOS 14+)
            try:
                r = await self.http.get(self.lease.captive_url, timeout=15)
                self.engine.observe("captive_api_ms", r.total_ms)
                try:
                    import json
                    info = json.loads(r.text)
                except ValueError:
                    info = {}
                if info.get("user-portal-url") and not self.portal:
                    self.portal = "{0.scheme}://{0.netloc}".format(urlsplit(info["user-portal-url"]))
                if info.get("captive") is False:
                    return "online"
            except HTTPError as e:
                self.engine.count("captive_api_errors")
                self.log(f"captive API failed: {e}", "warn")
        state, r = await self.probe()
        if state == "captive":
            self.engine.observe("redirect_ms", (time.monotonic() - t0) * 1000)
            self.portal = self.portal or "{0.scheme}://{0.netloc}".format(urlsplit(r.location))
            return "captive"
        if state == "online":
            return "online"
        self.fail(f"Captive portal: not detected ({r})")

    async def portal_page(self, path="/portal/"):
        try:
            r = await self.http.get(self.portal + path, timeout=40)
        except HTTPError as e:
            self.fail(f"Portal: unreachable ({e.stage})")
        self.engine.observe("portal_ms", r.total_ms)
        if r.status >= 500:
            self.fail(f"Portal: server error {r.status}")
        if r.status in (301, 302) and "/portal/status" in r.location:
            return r                      # auto-login (returning device)
        if "Quarantine" in r.text or "quarantin" in r.text.lower():
            self.mark_blocked("portal shows a quarantine notice")
        return r

    async def login(self, code, mode="voucher", extra=None, expect_ok=True):
        self.state = "login"
        page = await self.portal_page()
        if page.status in (301, 302):
            self.engine.count("auto_login")
            return True
        data = {"csrfmiddlewaretoken": csrf_of(page.text), "mode": mode, "dst": ""}
        if mode == "voucher":
            data["code"] = code
        data.update(extra or {})
        try:
            r = await self.http.post(self.portal + "/portal/", data,
                                     headers={"Referer": self.portal + "/portal/"}, timeout=40)
        except HTTPError as e:
            self.fail(f"Login: request failed ({e.stage})")
        self.engine.observe("login_ms", r.total_ms)
        if r.status in (301, 302, 303) and "/portal/" in r.location and "bye" not in r.location:
            self.engine.count("logins_ok")
            return True
        msg = error_of(r.text) or f"HTTP {r.status}"
        self.engine.count("logins_rejected")
        if r.status == 403:
            msg = "CSRF / forbidden (403)"
        if expect_ok:
            self.fail(f"Login rejected: {msg}")
        return msg

    async def buy(self):
        self.state = "paying"
        t0 = time.monotonic()
        page = await self.portal_page()
        plans = PLAN_RE.findall(page.text)
        if not plans:
            self.fail("Buy: no plans for sale on the portal (enable 'Show on portal' on a plan)")
        pk = self.engine.pick_plan(plans, self.rng)
        try:
            r = await self.http.get(f"{self.portal}/portal/buy/{pk}/", timeout=15)
        except HTTPError as e:
            self.fail(f"Buy: page failed ({e.stage})")
        gws = GW_RE.findall(r.text)
        if not gws:
            self.fail("Buy: no payment method enabled (add a Sandbox gateway for tests)")
        phone = "7" + "".join(str(self.rng.randrange(10)) for _ in range(6))
        try:
            r = await self.http.post(f"{self.portal}/portal/buy/{pk}/",
                                     {"csrfmiddlewaretoken": csrf_of(r.text), "gateway": gws[0], "phone": phone},
                                     headers={"Referer": f"{self.portal}/portal/buy/{pk}/"}, timeout=30)
        except HTTPError as e:
            self.fail(f"Buy: start failed ({e.stage})")
        if r.status not in (301, 302, 303) or "/portal/pay/" not in r.location:
            self.fail(f"Buy: could not start payment ({error_of(r.text) or r.status})")
        if not urlsplit(r.location).netloc.startswith(urlsplit(self.portal).netloc.split(":")[0]):
            self.fail("Buy: gateway sent the customer to an external checkout (use the Sandbox gateway)")
        ref_url = r.location.split("?")[0].rstrip("/") + "/?format=json"
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            await self.sleep(3)
            try:
                st = await self.http.get(ref_url, timeout=15)
            except HTTPError:
                continue
            if '"paid"' in st.text:
                import json
                self.code = json.loads(st.text).get("code")
                self.engine.observe("pay_ms", (time.monotonic() - t0) * 1000)
                self.engine.count("purchases")
                self.log(f"paid with mobile money, got {self.code}")
                return True
            if '"failed"' in st.text or '"expired"' in st.text:
                self.fail("Buy: payment failed")
        self.fail("Buy: payment never confirmed (90 s)")

    async def get_online(self):
        """From 'captive' to the first successful connectivity check."""
        st = await self.captive()
        if st == "online":
            self.engine.count("already_online")
        else:
            if self.access == "buy":
                await self.buy()
                await self.wait_online(after="payment")
            elif self.access == "trial":
                await self.login(None, mode="trial")
                await self.wait_online()
            elif self.access == "typo":
                for _ in range(self.rng.randint(1, 2)):
                    bad = "".join(self.rng.choice("0123456789") for _ in range(8))
                    msg = await self.login(bad, expect_ok=False)
                    self.engine.count("typos")
                    if msg is True:
                        break
                self.code = self.code or self.engine.take_code(self)
                await self.login(self.code)
                await self.wait_online()
            else:                         # voucher / shared
                self.code = self.code or self.engine.take_code(self)
                if not self.code:
                    self.fail("Voucher: none left in the pool")
                await self.login(self.code)
                await self.wait_online()
        self.online_at = time.monotonic()
        self.state = "online"
        self.engine.observe("internet_ms", (self.online_at - self.arrive_at) * 1000)
        self.engine.count("online_total")
        self.log(f"online in {(self.online_at - self.arrive_at):.1f}s ({self.ip}"
                 + (f", {self.code}" if self.code else "") + ")")

    async def wait_online(self, after="login", seconds=20):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            st, _ = await self.probe()
            if st == "online":
                return
            await asyncio.sleep(0.5)
        self.fail(f"No internet after {after} (still redirected to the portal)")

    def mark_blocked(self, why):
        if not self.blocked:
            self.blocked = True
            self.blocked_at = time.monotonic()
            self.engine.count("blocked_devices")
            for t in self.threats:
                if t.get("blocked") is None:
                    t["blocked"] = self.blocked_at - t["started"]
            self.log(f"cut off by EasyHotSpot Shield — {why}", "shield")

    def threat(self, kind, label):
        t = {"kind": kind, "label": label, "started": time.monotonic(), "detected": None, "blocked": None,
             "signature": ""}
        self.threats.append(t)
        self.engine.threat_started(self, t)
        return t

    async def status_check(self):
        if not self.portal:
            return None
        try:
            r = await self.http.get(self.portal + "/portal/status/?format=json", timeout=10)
            self.engine.observe("status_ms", r.total_ms)
            if r.status == 302:
                return False
            return True
        except HTTPError:
            return None

    async def leave(self, logout=False):
        final = self.state if self.state in ("failed", "refused") else "left"
        self.state = "leaving" if final == "left" else self.state
        if logout and self.http and getattr(self, "portal", None):
            try:
                page = await self.http.get(self.portal + "/portal/status/", timeout=10)
                await self.http.post(self.portal + "/portal/logout/", {"csrfmiddlewaretoken": csrf_of(page.text)},
                                     headers={"Referer": self.portal + "/portal/status/"}, timeout=10)
                self.engine.count("logouts")
            except HTTPError:
                pass
        if self.lease:
            await dhcp.release(self.ns, self.mac, self.lease)
        self.left_at = time.monotonic()
        self.lease = None
        self.state = final
