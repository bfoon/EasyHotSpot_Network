"""
A tiny stand-in for an EasyHotSpot box, for testing the simulator without the appliance:
a bridge with dnsmasq (DHCP + DNS), an nftables captive redirect and a mock portal that knows
vouchers, a sandbox purchase, the RFC 8908 API and the wrong-code pause.  Needs root.
"""
import asyncio
import json
import os
import re
import secrets
import subprocess
import uuid
from urllib.parse import parse_qs

BR, GW, CIDR = "mockbr", "10.20.0.1", "10.20.0.1/22"
PLAN = str(uuid.uuid4())


def sh(cmd, check=False):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, check=check)


def up(leasefile="/tmp/mock-ehs.leases"):
    down()
    sh(f"ip link add {BR} type bridge && ip addr add {CIDR} dev {BR} && ip link set {BR} up", check=True)
    sh("sysctl -qw net.ipv4.ip_forward=1")
    open(leasefile, "w").close()
    sh(f"dnsmasq --interface={BR} --bind-interfaces --except-interface=lo --port=53 --no-resolv --no-hosts "
       f"--dhcp-range=10.20.0.10,10.20.3.250,255.255.252.0,1h --dhcp-option=3,{GW} --dhcp-option=6,{GW} "
       f"--dhcp-option=114,\"http://login.hotspot/portal/api/captive\" --address=/login.hotspot/{GW} "
       f"--dhcp-authoritative --dhcp-leasefile={leasefile} --pid-file=/tmp/mock-ehs-dnsmasq.pid "
       "--dhcp-lease-max=5000 --log-dhcp --log-facility=/tmp/mock-dnsmasq.log" + (" --no-ping" if os.environ.get("NOPING") else ""), check=True)
    rules = f"""
table inet mockehs {{
  set auth {{ type ipv4_addr; }}
  chain natpre {{ type nat hook prerouting priority dstnat;
    iifname "{BR}" ip daddr {GW} return
    iifname "{BR}" ip saddr @auth return
    iifname "{BR}" tcp dport 80 redirect to :8880
  }}
  chain filt {{ type filter hook forward priority filter; policy accept;
    ct state established,related accept
    iifname "{BR}" ip saddr @auth accept
    iifname "{BR}" reject
  }}
}}"""
    p = subprocess.run(["nft", "-f", "-"], input=rules, text=True, capture_output=True)
    if p.returncode:
        raise RuntimeError(p.stderr)


def down():
    if os.path.exists("/tmp/mock-ehs-dnsmasq.pid"):
        sh("kill $(cat /tmp/mock-ehs-dnsmasq.pid) 2>/dev/null")
        if os.path.exists("/tmp/mock-ehs-dnsmasq.pid"):
            os.remove("/tmp/mock-ehs-dnsmasq.pid")
    sh("nft delete table inet mockehs 2>/dev/null")
    sh(f"ip link del {BR} 2>/dev/null")


class Portal:
    def __init__(self, codes, max_fail=5):
        self.codes = {c: [] for c in codes}
        self.fails = {}
        self.max_fail = max_fail
        self.payments = {}
        self.logins = 0

    def page(self, error="", status=200):
        tok = secrets.token_hex(16)
        err = f'<div class="err">{error}</div>' if error else ""
        body = (f'<html>{err}'
                f'<form method="post"><input type="hidden" name="csrfmiddlewaretoken" value="{tok}">'
                f'<input name="code"></form><a class="plan" href="/portal/buy/{PLAN}/">1h</a></html>')
        return status, {"Set-Cookie": f"ehs_csrf={tok}; Path=/"}, body

    def auth(self, ip):
        sh(f"nft add element inet mockehs auth {{ {ip} }}")
        sh(f"conntrack -D -s {ip} 2>/dev/null")

    async def handle(self, method, path, headers, body, ip, port):
        if port == 8880:
            return 302, {"Location": f"http://login.hotspot/portal/?dst=http://{headers.get('host', '')}{path}"}, ""
        base = path.split("?")[0]
        f = {k: v[0] for k, v in parse_qs(body).items()}
        if base == "/portal/api/captive":
            out = self.authed(ip)
            return 200, {"Content-Type": "application/captive+json"}, json.dumps(
                {"captive": not out, "user-portal-url": "http://login.hotspot/portal/"})
        if base == "/portal/" and method == "GET":
            return (302, {"Location": "/portal/status/"}, "") if self.authed(ip) else self.page()
        if base == "/portal/" and method == "POST":
            if self.fails.get(ip, 0) >= self.max_fail:
                return self.page("Too many wrong codes. Please wait 10 minutes and try again.", 400)
            code = f.get("code", "")
            if code not in self.codes:
                self.fails[ip] = self.fails.get(ip, 0) + 1
                return self.page("That code is not valid. Check it and try again.", 400)
            used = self.codes[code]
            if ip not in used and len(used) >= 1:
                return self.page("This code is already in use on 1 device(s). Log out there first.", 400)
            used.append(ip)
            self.auth(ip)
            self.logins += 1
            return 302, {"Location": "/portal/status/?welcome=1"}, ""
        if base.startswith("/portal/status"):
            if not self.authed(ip):
                return 302, {"Location": "/portal/"}, ""
            return 200, {"Content-Type": "application/json"}, '{"left":"59 min"}'
        if base.startswith("/portal/buy/") and method == "GET":
            return 200, {}, ('<input type="hidden" name="csrfmiddlewaretoken" value="x">'
                             '<input type="radio" name="gateway" value="sbx">')
        if base.startswith("/portal/buy/") and method == "POST":
            ref = secrets.token_hex(4).upper()
            self.payments[ref] = (ip, asyncio.get_running_loop().time())
            return 302, {"Location": f"/portal/pay/{ref}/"}, ""
        m = re.match(r"^/portal/pay/(\w+)/$", base)
        if m:
            pip, t = self.payments.get(m.group(1), (None, 0))
            if asyncio.get_running_loop().time() - t > 2:
                code = "P" + m.group(1)
                self.codes.setdefault(code, [pip])
                self.auth(pip)
                return 200, {}, json.dumps({"status": "paid", "code": code})
            return 200, {}, '{"status": "pending", "code": null}'
        if base == "/portal/logout":
            sh(f"nft delete element inet mockehs auth {{ {ip} }}")
            return 302, {"Location": "/portal/?bye=1"}, ""
        return 404, {}, "not found"

    def authed(self, ip):
        return re.search(rf"[{{ ,]{re.escape(ip)}[,\s}}]", sh("nft list set inet mockehs auth").stdout) is not None

    async def _client(self, reader, writer, port):
        ip = writer.get_extra_info("peername")[0]
        try:
            line = await reader.readline()
            method, path = line.decode().split(" ")[:2]
            headers = {}
            while True:
                h = await reader.readline()
                if h in (b"\r\n", b""):
                    break
                k, _, v = h.decode().partition(":")
                headers[k.strip().lower()] = v.strip()
            body = (await reader.readexactly(int(headers.get("content-length", 0)))).decode()
            st, hd, out = await self.handle(method, path, headers, body, ip, port)
            out = out.encode()
            hd.setdefault("Content-Type", "text/html")
            writer.write(f"HTTP/1.1 {st} X\r\n".encode() + "".join(f"{k}: {v}\r\n" for k, v in hd.items()).encode()
                         + f"Content-Length: {len(out)}\r\nConnection: close\r\n\r\n".encode() + out)
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    async def start(self):
        s1 = await asyncio.start_server(lambda r, w: self._client(r, w, 80), GW, 80)
        s2 = await asyncio.start_server(lambda r, w: self._client(r, w, 8880), "0.0.0.0", 8880)
        return [s1, s2]
