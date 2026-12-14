"""A real Asterisk for the tests: runs from a temporary folder with the files EHS Talk writes, and SIPp scenarios
that register desk phones and place calls through it. Skipped where Asterisk or SIPp are not installed."""
import os
import shutil
import socket
import subprocess
import tempfile
import time

ASTERISK = shutil.which("asterisk")
SIPP = shutil.which("sipp")
MODDIR = next((d for d in ("/usr/lib/x86_64-linux-gnu/asterisk/modules", "/usr/lib/aarch64-linux-gnu/asterisk/modules",
                           "/usr/lib/asterisk/modules") if os.path.isdir(d)), "")
NOLOAD = ["chan_iax2.so", "chan_skinny.so", "chan_mgcp.so", "chan_unistim.so", "res_xmpp.so", "chan_motif.so",
          "res_hep.so", "res_hep_pjsip.so", "res_hep_rtcp.so", "cdr_radius.so", "cel_radius.so", "chan_ooh323.so",
          "res_config_ldap.so", "res_snmp.so", "chan_dahdi.so", "res_pjsip_phoneprov.so", "res_phoneprovision.so",
          "res_ari.so", "res_stasis_test.so", "chan_console.so", "chan_alsa.so", "chan_oss.so", "res_calendar.so",
          "res_corosync.so", "cdr_pgsql.so", "cel_pgsql.so", "res_config_pgsql.so", "cdr_tds.so", "cel_tds.so"]


def available():
    return bool(ASTERISK and SIPP and MODDIR)


def asterisk_available():
    """Enough for the apps' tests (tests/talk_ws.py signs in and calls over the WebSocket, no SIPp needed)."""
    return bool(ASTERISK and MODDIR)


def box_modules():
    """modules.conf as the box's agent writes it (agent/talk.py), minus what a test never needs."""
    from agent.talk import MODULES_CONF
    head = "[modules]\nautoload=yes\n"
    return MODULES_CONF.replace(head, head + "".join(f"noload => {m}\n" for m in NOLOAD), 1)


def package_modules():
    """modules.conf as the asterisk package ships it (chan_sip loads) — the field's broken state."""
    return "[modules]\nautoload=yes\n" + "".join(f"noload => {m}\n" for m in NOLOAD)


class Box:
    def __init__(self, name, address):
        self.name, self.address = name, address
        self.dir = tempfile.mkdtemp(prefix=f"ast-{name}-")
        self.etc = os.path.join(self.dir, "etc")
        self.conf = os.path.join(self.etc, "asterisk.conf")
        self.proc = None

    def write(self, files, modules=None):
        os.makedirs(self.etc, exist_ok=True)
        for d in ("db", "spool", "run", "log/cdr-custom"):
            os.makedirs(os.path.join(self.dir, d), exist_ok=True)
        with open(self.conf, "w") as f:
            f.write(f"""[directories]
astetcdir => {self.etc}
astmoddir => {MODDIR}
astvarlibdir => /var/lib/asterisk
astdbdir => {self.dir}/db
astkeydir => /var/lib/asterisk
astdatadir => /usr/share/asterisk
astagidir => /usr/share/asterisk/agi-bin
astspooldir => {self.dir}/spool
astrundir => {self.dir}/run
astlogdir => {self.dir}/log
astsbindir => /usr/sbin
[options]
""")
        with open(os.path.join(self.etc, "modules.conf"), "w") as f:
            f.write(modules or box_modules())
        with open(os.path.join(self.etc, "logger.conf"), "w") as f:
            f.write("[general]\n[logfiles]\nmessages.log => notice,warning,error,verbose(3)\n")
        for name, content in files.items():
            with open(os.path.join(self.etc, name), "w") as f:
                f.write(content)

    def start(self, files, modules=None, extra=None):
        self.write(files, modules)
        for name, content in (extra or {}).items():          # e.g. the package's sip.conf, for chan_sip
            with open(os.path.join(self.etc, name), "w") as f:
                f.write(content)
        self.proc = subprocess.Popen([ASTERISK, "-C", self.conf, "-f", "-n", "-q"], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        for _ in range(100):
            if "Asterisk" in self.cli("core show version"):
                break
            time.sleep(0.2)
        for _ in range(100):                                 # PJSIP has read its configuration
            if "Objects found" in self.cli("pjsip show transports") and "ehs-" in self.cli("dialplan show"):
                break
            time.sleep(0.2)
        return self

    def reload(self, files):
        self.write(files)
        self.cli("module reload res_pjsip.so")
        self.cli("dialplan reload")

    def cli(self, cmd):
        r = subprocess.run([ASTERISK, "-C", self.conf, "-rx", cmd], capture_output=True, text=True, timeout=20)
        return r.stdout

    def log(self):
        try:
            with open(os.path.join(self.dir, "log", "messages.log")) as f:
                return f.read()
        except OSError:
            return ""

    def cdr(self):
        try:
            with open(os.path.join(self.dir, "log", "cdr-custom", "ehs.csv")) as f:
                return f.read()
        except OSError:
            return ""

    def stop(self):
        if self.proc:
            self.cli("core stop now")
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        shutil.rmtree(self.dir, ignore_errors=True)


REGISTER = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<scenario name="register a phone (its calls go to field2)">
  <send retrans="500"><![CDATA[
REGISTER sip:[remote_ip]:[remote_port] SIP/2.0
Via: SIP/2.0/UDP [local_ip]:[local_port];branch=[branch]
From: <sip:[field0]@[remote_ip]>;tag=[call_number]
To: <sip:[field0]@[remote_ip]>
Call-ID: [call_id]
CSeq: 1 REGISTER
Contact: <sip:[field0]@[field2]>
Max-Forwards: 70
Expires: 300
Content-Length: 0

]]></send>
  <recv response="401" auth="true"/>
  <send retrans="500"><![CDATA[
REGISTER sip:[remote_ip]:[remote_port] SIP/2.0
Via: SIP/2.0/UDP [local_ip]:[local_port];branch=[branch]
From: <sip:[field0]@[remote_ip]>;tag=[call_number]
To: <sip:[field0]@[remote_ip]>
Call-ID: [call_id]
CSeq: 2 REGISTER
Contact: <sip:[field0]@[field2]>
[field1]
Max-Forwards: 70
Expires: 300
Content-Length: 0

]]></send>
  <recv response="200"/>
</scenario>
"""

ANSWER = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<scenario name="answer one call">
  <recv request="INVITE" crlf="true"/>
  <send><![CDATA[
SIP/2.0 180 Ringing
[last_Via:]
[last_From:]
[last_To:];tag=[pid]callee
[last_Call-ID:]
[last_CSeq:]
Contact: <sip:callee@[local_ip]:[local_port]>
Content-Length: 0

]]></send>
  <send retrans="500"><![CDATA[
SIP/2.0 200 OK
[last_Via:]
[last_From:]
[last_To:];tag=[pid]callee
[last_Call-ID:]
[last_CSeq:]
Contact: <sip:callee@[local_ip]:[local_port]>
Content-Type: application/sdp
Content-Length: [len]

v=0
o=callee 1 1 IN IP4 [local_ip]
s=-
c=IN IP4 [local_ip]
t=0 0
m=audio [media_port] RTP/AVP 0
a=rtpmap:0 PCMU/8000

]]></send>
  <recv request="ACK" crlf="true"/>
  <recv request="BYE" timeout="30000"/>
  <send><![CDATA[
SIP/2.0 200 OK
[last_Via:]
[last_From:]
[last_To:]
[last_Call-ID:]
[last_CSeq:]
Content-Length: 0

]]></send>
</scenario>
"""

CALL = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<scenario name="call a number">
  <send retrans="500"><![CDATA[
INVITE sip:[field2]@[remote_ip]:[remote_port] SIP/2.0
Via: SIP/2.0/UDP [local_ip]:[local_port];branch=[branch]
From: <sip:[field0]@[remote_ip]>;tag=[call_number]
To: <sip:[field2]@[remote_ip]>
Call-ID: [call_id]
CSeq: 1 INVITE
Contact: <sip:[field0]@[local_ip]:[local_port]>
Max-Forwards: 70
Content-Type: application/sdp
Content-Length: [len]

v=0
o=caller 1 1 IN IP4 [local_ip]
s=-
c=IN IP4 [local_ip]
t=0 0
m=audio [media_port] RTP/AVP 0
a=rtpmap:0 PCMU/8000

]]></send>
  <recv response="100" optional="true"/>
  <recv response="401" auth="true"/>
  <send><![CDATA[
ACK sip:[field2]@[remote_ip]:[remote_port] SIP/2.0
Via: SIP/2.0/UDP [local_ip]:[local_port];branch=[branch]
From: <sip:[field0]@[remote_ip]>;tag=[call_number]
To: <sip:[field2]@[remote_ip]>[peer_tag_param]
Call-ID: [call_id]
CSeq: 1 ACK
Content-Length: 0

]]></send>
  <send retrans="500"><![CDATA[
INVITE sip:[field2]@[remote_ip]:[remote_port] SIP/2.0
Via: SIP/2.0/UDP [local_ip]:[local_port];branch=[branch]
From: <sip:[field0]@[remote_ip]>;tag=[call_number]
To: <sip:[field2]@[remote_ip]>
Call-ID: [call_id]
CSeq: 2 INVITE
Contact: <sip:[field0]@[local_ip]:[local_port]>
[field1]
Max-Forwards: 70
Content-Type: application/sdp
Content-Length: [len]

v=0
o=caller 1 1 IN IP4 [local_ip]
s=-
c=IN IP4 [local_ip]
t=0 0
m=audio [media_port] RTP/AVP 0
a=rtpmap:0 PCMU/8000

]]></send>
  <recv response="100" optional="true"/>
  <recv response="180" optional="true"/>
  <recv response="183" optional="true"/>
  <recv response="200" rtd="true"/>
  <send><![CDATA[
ACK sip:[field2]@[remote_ip]:[remote_port] SIP/2.0
Via: SIP/2.0/UDP [local_ip]:[local_port];branch=[branch]
From: <sip:[field0]@[remote_ip]>;tag=[call_number]
To: <sip:[field2]@[remote_ip]>[peer_tag_param]
Call-ID: [call_id]
CSeq: 2 ACK
Content-Length: 0

]]></send>
  <pause milliseconds="1500"/>
  <send retrans="500"><![CDATA[
BYE sip:[field2]@[remote_ip]:[remote_port] SIP/2.0
Via: SIP/2.0/UDP [local_ip]:[local_port];branch=[branch]
From: <sip:[field0]@[remote_ip]>;tag=[call_number]
To: <sip:[field2]@[remote_ip]>[peer_tag_param]
Call-ID: [call_id]
CSeq: 3 BYE
Content-Length: 0

]]></send>
  <recv response="200"/>
</scenario>
"""


def free_port(host="127.0.0.1"):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((host, 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _rtp():
    import random
    p = random.randrange(30000, 60000, 2)
    return ["-min_rtp_port", str(p), "-max_rtp_port", str(p + 20)]


class Phone:
    """A desk phone (SIPp) that registers and waits for one call."""

    def __init__(self, box, number, secret, local_ip="127.0.0.1", port=None):
        self.box, self.number, self.secret, self.ip = box, number, secret, local_ip
        self.port = port or free_port(local_ip)
        self.dir = tempfile.mkdtemp(prefix="sipp-")

    def _csv(self, extra=""):
        p = os.path.join(self.dir, "u.csv")
        with open(p, "w") as f:
            f.write(f"SEQUENTIAL\n{self.number};[authentication username={self.number} password={self.secret}];{extra}\n")
        return p

    def answer(self):
        """Wait for one call on this phone's port (in the background) and register that port with the box."""
        sc = os.path.join(self.dir, "answer.xml")
        with open(sc, "w") as f:
            f.write(ANSWER)
        self.proc = subprocess.Popen(
            [SIPP, "-sf", sc, "-i", self.ip, "-p", str(self.port), "-m", "1", *_rtp(), "-timeout", "40s",
             "-nostdin", "-trace_err", "-error_file", os.path.join(self.dir, "err.log")],
            stdout=subprocess.DEVNULL, stderr=open(os.path.join(self.dir, "stderr.log"), "w"), cwd=self.dir)
        time.sleep(0.3)
        return self if self.register() == 0 else self

    def register(self):
        sc = os.path.join(self.dir, "reg.xml")
        with open(sc, "w") as f:
            f.write(REGISTER)
        r = subprocess.run(
            [SIPP, f"{self.box.address}:5060", "-sf", sc, "-inf", self._csv(f"{self.ip}:{self.port}"), "-i",
             self.ip, "-p", str(free_port(self.ip)), "-m", "1", "-timeout", "10s", "-nostdin", "-trace_err",
             "-error_file", os.path.join(self.dir, "regerr.log")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=self.dir, timeout=20)
        self.registered = r.returncode == 0
        return r.returncode

    def wait(self, timeout=40):
        return self.proc.wait(timeout)

    def call(self, to, timeout=40):
        """Place a call to `to`; returns SIPp's exit code (0 = answered and hung up properly)."""
        sc = os.path.join(self.dir, "call.xml")
        with open(sc, "w") as f:
            f.write(CALL)
        try:
            r = subprocess.run(
                [SIPP, f"{self.box.address}:5060", "-sf", sc, "-inf", self._csv(to), "-i", self.ip, "-p",
                 str(free_port(self.ip)), "-m", "1", *_rtp(), "-timeout", f"{timeout}s",
                 "-nostdin", "-trace_err", "-error_file", os.path.join(self.dir, "callerr.log")],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=self.dir, timeout=timeout + 5)
        except subprocess.TimeoutExpired:            # refused calls can leave SIPp waiting: that is a failed call
            return 99
        return r.returncode

    def errors(self):
        out = ""
        for n in ("err.log", "callerr.log", "stderr.log", "regerr.log"):
            try:
                with open(os.path.join(self.dir, n)) as f:
                    out += f.read()[-1500:]
            except OSError:
                pass
        return out
