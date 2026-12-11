"""
A small ONVIF client — the standard almost every IP camera speaks (Profile S / T).  SOAP over HTTP with the
WS-Security UsernameToken digest; no extra packages.

What the box uses: device information, the media profiles and their stream / snapshot addresses, night vision
(the IR-cut filter, Imaging service), PTZ (move, stop, presets), relay outputs (a siren or a light wired to the
camera), and the camera's clock (evidence needs the right time).  Camera clocks are often wrong: the digest is
made with the camera's own time, so authentication works anyway.
"""
import base64
import datetime
import hashlib
import os
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote, urlsplit, urlunsplit

import requests

NS = {
    "tds": "http://www.onvif.org/ver10/device/wsdl", "trt": "http://www.onvif.org/ver10/media/wsdl",
    "tr2": "http://www.onvif.org/ver20/media/wsdl", "timg": "http://www.onvif.org/ver20/imaging/wsdl",
    "tptz": "http://www.onvif.org/ver20/ptz/wsdl", "tt": "http://www.onvif.org/ver10/schema",
}
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
DIGEST = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest"
B64 = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary"
PORTS = (80, 8000, 8080, 8899, 2020, 10080, 5000, 888)


class OnvifError(RuntimeError):
    pass


def _ln(tag):
    return tag.rsplit("}", 1)[-1]


def find(el, *path):
    """First descendant following local names (namespaces vary between makers)."""
    cur = [el]
    for name in path:
        nxt = []
        for c in cur:
            nxt += [d for d in c.iter() if _ln(d.tag) == name and d is not c]
        if not nxt:
            return None
        cur = nxt[:1]
    return cur[0]


def findall(el, name):
    return [d for d in el.iter() if _ln(d.tag) == name]


def text(el, *path, default=""):
    e = find(el, *path) if path else el
    return (e.text or "").strip() if e is not None and e.text else default


class Onvif:
    def __init__(self, host, port=80, user="", password="", timeout=6, scheme="http"):
        self.host, self.port, self.user, self.pw, self.timeout = host, int(port or 80), user or "", password or "", timeout
        self.base = f"{scheme}://{host}:{self.port}"
        self.xaddr = {"device": f"{self.base}/onvif/device_service"}
        self.offset = datetime.timedelta(0)
        self.s = requests.Session()

    # ------------------------------------------------------------------ soap
    def _security(self):
        if not self.user:
            return ""
        nonce = os.urandom(16)
        created = (datetime.datetime.now(datetime.timezone.utc) + self.offset).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + self.pw.encode()).digest()).decode()
        u = self.user.replace("&", "&amp;").replace("<", "&lt;")
        return (f'<s:Header><Security s:mustUnderstand="1" xmlns="{WSSE}"><UsernameToken><Username>{u}</Username>'
                f'<Password Type="{DIGEST}">{digest}</Password><Nonce EncodingType="{B64}">'
                f'{base64.b64encode(nonce).decode()}</Nonce><Created xmlns="{WSU}">{created}</Created>'
                f"</UsernameToken></Security></s:Header>")

    def call(self, service, body, auth=True):
        url = self._fix(self.xaddr.get(service) or self.xaddr["device"])
        ns = " ".join(f'xmlns:{k}="{v}"' for k, v in NS.items())
        env = (f'<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
               f'{ns}>{self._security() if auth else ""}<s:Body>{body}</s:Body></s:Envelope>')
        try:
            r = self.s.post(url, data=env.encode(), timeout=self.timeout,
                            headers={"Content-Type": "application/soap+xml; charset=utf-8"})
        except requests.RequestException as e:
            raise OnvifError(f"no answer from {self.host}:{self.port} ({e.__class__.__name__})") from None
        if r.status_code == 401 and auth and self.user:     # a few cameras want HTTP digest on top
            r = self.s.post(url, data=env.encode(), timeout=self.timeout,
                            auth=requests.auth.HTTPDigestAuth(self.user, self.pw),
                            headers={"Content-Type": "application/soap+xml; charset=utf-8"})
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            raise OnvifError(f"not an ONVIF answer (HTTP {r.status_code})") from None
        fault = find(root, "Fault")
        if fault is not None:
            reason = " ".join(t.strip() for t in (find(fault, "Reason") or fault).itertext() if t.strip())
            if "auth" in reason.lower() or "sender not authorized" in reason.lower() or r.status_code in (400, 401):
                raise OnvifError("the camera refused the user name or password")
            raise OnvifError(reason[:200] or "the camera reported an error")
        return root

    def _fix(self, url):
        """Cameras behind NAT or with a wrong address in their answers: keep the path, use the address we reach."""
        try:
            p = urlsplit(url)
            return urlunsplit((p.scheme or "http", f"{self.host}:{p.port or self.port}" if p.port else f"{self.host}:{self.port}",
                               p.path, p.query, ""))
        except ValueError:
            return url

    # ------------------------------------------------------------------ device
    def sync_clock(self):
        """Learn the camera's clock (no password needed) so the digest is accepted however wrong it is."""
        root = self.call("device", "<tds:GetSystemDateAndTime/>", auth=False)
        utc = find(root, "UTCDateTime")
        if utc is None:
            return None
        try:
            cam = datetime.datetime(int(text(utc, "Year")), int(text(utc, "Month")), int(text(utc, "Day")),
                                    int(text(utc, "Hour")), int(text(utc, "Minute")), int(text(utc, "Second")),
                                    tzinfo=datetime.timezone.utc)
        except ValueError:
            return None
        self.offset = cam - datetime.datetime.now(datetime.timezone.utc)
        return {"camera_utc": cam.isoformat(), "offset_s": round(self.offset.total_seconds(), 1),
                "ntp": text(root, "DateTimeType") == "NTP"}

    def device_info(self):
        r = self.call("device", "<tds:GetDeviceInformation/>")
        return {k.lower(): text(r, k) for k in ("Manufacturer", "Model", "FirmwareVersion", "SerialNumber", "HardwareId")}

    def capabilities(self):
        r = self.call("device", "<tds:GetCapabilities><tds:Category>All</tds:Category></tds:GetCapabilities>")
        out = {}
        for name, key in (("Media", "media"), ("PTZ", "ptz"), ("Imaging", "imaging"), ("Events", "events"),
                          ("DeviceIO", "deviceio")):
            el = find(r, name)
            if el is not None:
                x = text(el, "XAddr")
                if x:
                    out[key] = x
        try:                                   # Media2 (H.265 profiles) lives only in GetServices
            s = self.call("device", "<tds:GetServices><tds:IncludeCapability>false</tds:IncludeCapability></tds:GetServices>")
            for svc in findall(s, "Service"):
                ns, x = text(svc, "Namespace"), text(svc, "XAddr")
                if ns == NS["tr2"] and x:
                    out["media2"] = x
                elif ns == NS["timg"] and x and "imaging" not in out:
                    out["imaging"] = x
                elif ns == NS["tptz"] and x and "ptz" not in out:
                    out["ptz"] = x
        except OnvifError:
            pass
        self.xaddr.update(out)
        return out

    def mac(self):
        try:
            r = self.call("device", "<tds:GetNetworkInterfaces/>")
            return text(r, "HwAddress").upper()
        except OnvifError:
            return ""

    def profiles(self):
        r = self.call("media", "<trt:GetProfiles/>")
        out = []
        for p in findall(r, "Profiles"):
            ve = find(p, "VideoEncoderConfiguration")
            vs = find(p, "VideoSourceConfiguration")
            ae = find(p, "AudioEncoderConfiguration")
            ptz = find(p, "PTZConfiguration")
            out.append({"token": p.get("token", ""), "name": text(p, "Name"),
                        "encoding": text(ve, "Encoding") if ve is not None else "",
                        "width": int(text(ve, "Resolution", "Width", default="0") or 0) if ve is not None else 0,
                        "height": int(text(ve, "Resolution", "Height", default="0") or 0) if ve is not None else 0,
                        "fps": float(text(ve, "FrameRateLimit", default="0") or 0) if ve is not None else 0,
                        "kbps": int(text(ve, "BitrateLimit", default="0") or 0) if ve is not None else 0,
                        "source": text(vs, "SourceToken") if vs is not None else "",
                        "audio": text(ae, "Encoding") if ae is not None else "",
                        "ptz": ptz is not None})
        return out

    def stream_uri(self, token):
        r = self.call("media", "<trt:GetStreamUri><trt:StreamSetup><tt:Stream>RTP-Unicast</tt:Stream><tt:Transport>"
                               f"<tt:Protocol>RTSP</tt:Protocol></tt:Transport></trt:StreamSetup>"
                               f"<trt:ProfileToken>{_x(token)}</trt:ProfileToken></trt:GetStreamUri>")
        return text(r, "Uri")

    def snapshot_uri(self, token):
        try:
            r = self.call("media", f"<trt:GetSnapshotUri><trt:ProfileToken>{_x(token)}</trt:ProfileToken></trt:GetSnapshotUri>")
            return text(r, "Uri")
        except OnvifError:
            return ""

    def audio_outputs(self):
        try:
            r = self.call("media", "<trt:GetAudioOutputs/>")
            return len(findall(r, "AudioOutputs"))
        except OnvifError:
            return 0

    # ------------------------------------------------------------------ night vision
    def ir_modes(self, source):
        if "imaging" not in self.xaddr:
            return []
        try:
            r = self.call("imaging", f"<timg:GetOptions><timg:VideoSourceToken>{_x(source)}</timg:VideoSourceToken></timg:GetOptions>")
        except OnvifError:
            return []
        return [(e.text or "").strip().upper() for e in findall(r, "IrCutFilterModes") if e.text]

    def ir_get(self, source):
        r = self.call("imaging", f"<timg:GetImagingSettings><timg:VideoSourceToken>{_x(source)}</timg:VideoSourceToken>"
                                 "</timg:GetImagingSettings>")
        return text(r, "IrCutFilter").upper()

    def ir_set(self, source, mode):
        """mode: AUTO, ON (filter in: colour, no IR) or OFF (filter out: night, infrared)."""
        self.call("imaging", f"<timg:SetImagingSettings><timg:VideoSourceToken>{_x(source)}</timg:VideoSourceToken>"
                             f"<timg:ImagingSettings><tt:IrCutFilter>{mode}</tt:IrCutFilter></timg:ImagingSettings>"
                             "<timg:ForcePersistence>true</timg:ForcePersistence></timg:SetImagingSettings>")

    # ------------------------------------------------------------------ PTZ
    def ptz_move(self, token, x=0.0, y=0.0, zoom=0.0):
        self.call("ptz", f"<tptz:ContinuousMove><tptz:ProfileToken>{_x(token)}</tptz:ProfileToken><tptz:Velocity>"
                         f'<tt:PanTilt x="{x:.2f}" y="{y:.2f}"/><tt:Zoom x="{zoom:.2f}"/></tptz:Velocity></tptz:ContinuousMove>')

    def ptz_stop(self, token):
        self.call("ptz", f"<tptz:Stop><tptz:ProfileToken>{_x(token)}</tptz:ProfileToken><tptz:PanTilt>true</tptz:PanTilt>"
                         "<tptz:Zoom>true</tptz:Zoom></tptz:Stop>")

    def ptz_presets(self, token):
        r = self.call("ptz", f"<tptz:GetPresets><tptz:ProfileToken>{_x(token)}</tptz:ProfileToken></tptz:GetPresets>")
        return [{"token": p.get("token", ""), "name": text(p, "Name") or p.get("token", "")} for p in findall(r, "Preset")]

    def ptz_goto(self, token, preset):
        self.call("ptz", f"<tptz:GotoPreset><tptz:ProfileToken>{_x(token)}</tptz:ProfileToken>"
                         f"<tptz:PresetToken>{_x(preset)}</tptz:PresetToken></tptz:GotoPreset>")

    def ptz_save(self, token, name):
        r = self.call("ptz", f"<tptz:SetPreset><tptz:ProfileToken>{_x(token)}</tptz:ProfileToken>"
                             f"<tptz:PresetName>{_x(name)}</tptz:PresetName></tptz:SetPreset>")
        return text(r, "PresetToken")

    # ------------------------------------------------------------------ relays, clock
    def relays(self):
        try:
            r = self.call("device", "<tds:GetRelayOutputs/>")
        except OnvifError:
            return []
        return [e.get("token", "") for e in findall(r, "RelayOutputs") if e.get("token")]

    def relay(self, token, on):
        self.call("device", f"<tds:SetRelayOutputState><tds:RelayOutputToken>{_x(token)}</tds:RelayOutputToken>"
                            f"<tds:LogicalState>{'active' if on else 'inactive'}</tds:LogicalState></tds:SetRelayOutputState>")

    def set_clock(self, ntp_server=None):
        """Set the camera's clock to the box's (UTC) and, when given, make it follow the box's time server."""
        now = datetime.datetime.now(datetime.timezone.utc)
        if ntp_server:
            try:
                self.call("device", "<tds:SetNTP><tds:FromDHCP>false</tds:FromDHCP><tds:NTPManual><tt:Type>IPv4</tt:Type>"
                                    f"<tt:IPv4Address>{_x(ntp_server)}</tt:IPv4Address></tds:NTPManual></tds:SetNTP>")
            except OnvifError:
                ntp_server = None
        self.call("device", f"<tds:SetSystemDateAndTime><tds:DateTimeType>{'NTP' if ntp_server else 'Manual'}"
                            "</tds:DateTimeType><tds:DaylightSavings>false</tds:DaylightSavings>"
                            "<tds:TimeZone><tt:TZ>UTC0</tt:TZ></tds:TimeZone><tds:UTCDateTime>"
                            f"<tt:Time><tt:Hour>{now.hour}</tt:Hour><tt:Minute>{now.minute}</tt:Minute>"
                            f"<tt:Second>{now.second}</tt:Second></tt:Time><tt:Date><tt:Year>{now.year}</tt:Year>"
                            f"<tt:Month>{now.month}</tt:Month><tt:Day>{now.day}</tt:Day></tt:Date></tds:UTCDateTime>"
                            "</tds:SetSystemDateAndTime>")
        self.offset = datetime.timedelta(0)

    def reboot(self):
        self.call("device", "<tds:SystemReboot/>")

    # ------------------------------------------------------------------ everything at once
    def survey(self):
        """All the box needs to add the camera."""
        clock = None
        try:
            clock = self.sync_clock()
        except OnvifError:
            pass
        info = self.device_info()
        caps = self.capabilities()
        profs = self.profiles() if "media" in caps or True else []
        for p in profs:
            try:
                p["uri"] = with_credentials(self.stream_uri(p["token"]), self.user, self.pw)
            except OnvifError as e:
                p["uri"], p["error"] = "", str(e)
        snap = self.snapshot_uri(profs[0]["token"]) if profs else ""
        source = next((p["source"] for p in profs if p.get("source")), "")
        ir = self.ir_modes(source) if source else []
        ptz = [p for p in profs if p.get("ptz")] and "ptz" in caps
        presets = []
        if ptz:
            try:
                presets = self.ptz_presets(profs[0]["token"])
            except OnvifError:
                pass
        return {"info": info, "mac": self.mac(), "clock": clock, "xaddr": dict(self.xaddr), "profiles": profs,
                "snapshot": snap, "source": source, "ir_modes": ir, "ptz": bool(ptz), "presets": presets,
                "relays": self.relays(), "audio_out": self.audio_outputs(),
                "audio_in": any(p.get("audio") for p in profs)}


def _x(v):
    return str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def with_credentials(url, user, pw):
    if not url or not user or "@" in url.split("//", 1)[-1].split("/", 1)[0]:
        return url
    return re.sub(r"^(\w+://)", lambda m: f"{m.group(1)}{quote(user, safe='')}:{quote(pw or '', safe='')}@", url, count=1)


def find_port(host, user, password, ports=PORTS, timeout=3):
    """The port the camera's ONVIF service answers on."""
    for port in ports:
        cam = Onvif(host, port, user, password, timeout=timeout)
        try:
            cam.sync_clock()
            return port
        except OnvifError:
            continue
    return None
