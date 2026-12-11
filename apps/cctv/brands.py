"""
Camera makers the box knows: their stream addresses, snapshot address, and how to switch night vision, the
white light and the siren.  ONVIF (any brand) is always tried first: these presets fill in what ONVIF does not
answer, and cover cameras without ONVIF.

Placeholders: {cred} = "user:password@" (URL-encoded) or "", {host}, {rtsp} / {http} ports, {ch} channel (1…),
{ch0} channel − 1, {ch2} two-digit channel, {user} / {pw} URL-encoded.
"""
from urllib.parse import quote

BRANDS = [
    {"key": "onvif", "label": "Any ONVIF camera (recommended)", "oem": "Every major brand: Profile S / T",
     "main": "", "sub": "", "snap": "", "ir": "onvif", "notes": "The box asks the camera for its streams."},
    {"key": "hikvision", "label": "Hikvision", "oem": "HiLook, HiWatch, Annke, LTS, Uniden, many OEMs",
     "main": "rtsp://{cred}{host}:{rtsp}/Streaming/Channels/{ch}01", "sub": "rtsp://{cred}{host}:{rtsp}/Streaming/Channels/{ch}02",
     "snap": "http://{host}:{http}/ISAPI/Streaming/channels/{ch}01/picture", "ir": "hikvision", "light": "hikvision",
     "siren": "hikvision", "auth": "digest", "two_way": "isapi", "mac": ["28:57:BE", "44:19:B6", "BC:AD:28", "C0:56:E3",
                                                                        "4C:BD:8F", "54:C4:15", "A4:14:37", "E0:50:8B"]},
    {"key": "dahua", "label": "Dahua", "oem": "Amcrest, Lorex, IMOU, EmpireTech, Honeywell Performance, many OEMs",
     "main": "rtsp://{cred}{host}:{rtsp}/cam/realmonitor?channel={ch}&subtype=0",
     "sub": "rtsp://{cred}{host}:{rtsp}/cam/realmonitor?channel={ch}&subtype=1",
     "snap": "http://{host}:{http}/cgi-bin/snapshot.cgi?channel={ch}", "ir": "dahua", "light": "dahua", "siren": "dahua",
     "auth": "digest", "mac": ["3C:EF:8C", "90:02:A9", "E0:50:8B", "4C:11:BF", "9C:14:63", "BC:32:5F", "38:AF:29"]},
    {"key": "amcrest", "label": "Amcrest", "oem": "Dahua inside",
     "main": "rtsp://{cred}{host}:{rtsp}/cam/realmonitor?channel={ch}&subtype=0",
     "sub": "rtsp://{cred}{host}:{rtsp}/cam/realmonitor?channel={ch}&subtype=1",
     "snap": "http://{host}:{http}/cgi-bin/snapshot.cgi?channel={ch}", "ir": "dahua", "light": "dahua", "auth": "digest",
     "mac": ["9C:8E:CD"]},
    {"key": "reolink", "label": "Reolink", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/h264Preview_{ch2}_main", "sub": "rtsp://{cred}{host}:{rtsp}/h264Preview_{ch2}_sub",
     "snap": "http://{host}:{http}/cgi-bin/api.cgi?cmd=Snap&channel={ch0}&rs=ehs&user={user}&password={pw}",
     "ir": "reolink", "light": "reolink", "siren": "reolink", "mac": ["EC:71:DB", "B4:6D:C2"],
     "notes": "12 MP / 4K H.265 models: Preview_01_main. Turn on RTSP and ONVIF in the camera's network settings."},
    {"key": "axis", "label": "Axis", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/axis-media/media.amp?videocodec=h264",
     "sub": "rtsp://{cred}{host}:{rtsp}/axis-media/media.amp?videocodec=h264&resolution=640x360",
     "snap": "http://{host}:{http}/axis-cgi/jpg/image.cgi", "ir": "axis", "auth": "digest",
     "mac": ["00:40:8C", "AC:CC:8E", "B8:A4:4F", "E8:27:25"]},
    {"key": "uniview", "label": "Uniview (UNV)", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/unicast/c{ch}/s0/live", "sub": "rtsp://{cred}{host}:{rtsp}/unicast/c{ch}/s1/live",
     "snap": "", "ir": "onvif", "mac": ["48:EA:63", "C4:79:05"]},
    {"key": "tapo", "label": "TP-Link Tapo / VIGI", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/stream1", "sub": "rtsp://{cred}{host}:{rtsp}/stream2", "snap": "",
     "ir": "onvif", "mac": ["5C:62:8B", "54:AF:97", "3C:84:6A", "A8:42:A1", "1C:61:B4"],
     "notes": "Make a 'camera account' in the Tapo app (Advanced settings) and use it here."},
    {"key": "ubiquiti", "label": "Ubiquiti UniFi Protect", "oem": "",
     "main": "rtsps://{host}:7441/PASTE-THE-TOKEN?enableSrtp", "sub": "", "snap": "", "ir": "",
     "notes": "In UniFi Protect: camera › Settings › Advanced › RTSPS, then paste the address as the main stream.",
     "mac": ["24:5A:4C", "78:8A:20", "FC:EC:DA", "E0:63:DA"]},
    {"key": "hanwha", "label": "Hanwha Vision (Wisenet / Samsung)", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/profile2/media.smp", "sub": "rtsp://{cred}{host}:{rtsp}/profile3/media.smp",
     "snap": "http://{host}:{http}/stw-cgi/video.cgi?msubmenu=snapshot&action=view", "ir": "onvif", "auth": "digest",
     "mac": ["00:09:18", "00:16:6C"]},
    {"key": "bosch", "label": "Bosch", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/?h26x=4&line={ch}&inst=1", "sub": "rtsp://{cred}{host}:{rtsp}/?h26x=4&line={ch}&inst=2",
     "snap": "http://{host}:{http}/snap.jpg", "ir": "onvif", "mac": ["00:07:5F"]},
    {"key": "vivotek", "label": "Vivotek", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/live1s1.sdp", "sub": "rtsp://{cred}{host}:{rtsp}/live1s2.sdp",
     "snap": "http://{host}:{http}/cgi-bin/viewer/video.jpg", "ir": "onvif", "mac": ["00:02:D1"]},
    {"key": "foscam", "label": "Foscam", "oem": "",
     "main": "rtsp://{cred}{host}:88/videoMain", "sub": "rtsp://{cred}{host}:88/videoSub",
     "snap": "http://{host}:88/cgi-bin/CGIProxy.fcgi?cmd=snapPicture2&usr={user}&pwd={pw}", "ir": "foscam",
     "mac": ["C4:D6:55", "00:62:6E"]},
    {"key": "ezviz", "label": "EZVIZ", "oem": "Hikvision consumer range",
     "main": "rtsp://{cred}{host}:{rtsp}/h264/ch{ch}/main/av_stream", "sub": "rtsp://{cred}{host}:{rtsp}/h264/ch{ch}/sub/av_stream",
     "snap": "", "ir": "", "notes": "User admin, password = the verification code on the camera's label."},
    {"key": "imou", "label": "IMOU", "oem": "Dahua consumer range",
     "main": "rtsp://{cred}{host}:{rtsp}/cam/realmonitor?channel={ch}&subtype=0",
     "sub": "rtsp://{cred}{host}:{rtsp}/cam/realmonitor?channel={ch}&subtype=1", "snap": "", "ir": "",
     "notes": "User admin, password = the safety code on the camera's label."},
    {"key": "milesight", "label": "Milesight", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/main", "sub": "rtsp://{cred}{host}:{rtsp}/sub", "snap": "", "ir": "onvif"},
    {"key": "panasonic", "label": "i-PRO (Panasonic)", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/MediaInput/h264/stream_1", "sub": "rtsp://{cred}{host}:{rtsp}/MediaInput/h264/stream_2",
     "snap": "http://{host}:{http}/cgi-bin/camera", "ir": "onvif"},
    {"key": "sony", "label": "Sony", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/media/video1", "sub": "rtsp://{cred}{host}:{rtsp}/media/video2", "snap": "",
     "ir": "onvif"},
    {"key": "grandstream", "label": "Grandstream", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/0", "sub": "rtsp://{cred}{host}:{rtsp}/4",
     "snap": "http://{host}:{http}/snapshot/view0.jpg", "ir": "onvif"},
    {"key": "swann", "label": "Swann DVR / NVR", "oem": "",
     "main": "rtsp://{cred}{host}:{rtsp}/ch{ch2}/0", "sub": "rtsp://{cred}{host}:{rtsp}/ch{ch2}/1", "snap": "", "ir": ""},
    {"key": "xmeye", "label": "XMEye / Xiongmai / generic DVR", "oem": "Cheap DVRs and cameras on the XMEye app",
     "main": "rtsp://{host}:{rtsp}/user={user}&password={pw}&channel={ch}&stream=0.sdp",
     "sub": "rtsp://{host}:{rtsp}/user={user}&password={pw}&channel={ch}&stream=1.sdp", "snap": "", "ir": "",
     "notes": "Also works through go2rtc: dvrip://user:password@host:34567?channel=0"},
    {"key": "eufy", "label": "eufy", "oem": "", "main": "rtsp://{cred}{host}:{rtsp}/live0", "sub": "", "snap": "",
     "ir": "", "notes": "Turn on RTSP for the camera in the eufy app."},
    {"key": "wyze", "label": "Wyze (RTSP firmware / bridge)", "oem": "", "main": "rtsp://{cred}{host}:{rtsp}/live",
     "sub": "", "snap": "", "ir": ""},
    {"key": "mobotix", "label": "MOBOTIX", "oem": "", "main": "rtsp://{cred}{host}:{rtsp}/stream0/mobotix.h264",
     "sub": "", "snap": "http://{host}:{http}/record/current.jpg", "ir": "onvif"},
    {"key": "avigilon", "label": "Avigilon", "oem": "", "main": "rtsp://{cred}{host}:{rtsp}/defaultPrimary?streamType=u",
     "sub": "rtsp://{cred}{host}:{rtsp}/defaultSecondary?streamType=u", "snap": "", "ir": "onvif"},
    {"key": "generic_rtsp", "label": "Other camera — I have its RTSP address", "oem": "", "main": "", "sub": "",
     "snap": "", "ir": ""},
    {"key": "mjpeg", "label": "HTTP / MJPEG / HLS / RTMP stream", "oem": "Old IP cams, phones (IP Webcam), encoders",
     "main": "", "sub": "", "snap": "", "ir": ""},
    {"key": "usb", "label": "USB webcam on the box", "oem": "", "main": "/dev/video0", "sub": "", "snap": "", "ir": ""},
    {"key": "go2rtc", "label": "Special source (Tapo cloud, Ring, Nest, Xiaomi, HomeKit…)", "oem": "via go2rtc",
     "main": "", "sub": "", "snap": "", "ir": "",
     "notes": "Paste any go2rtc source, e.g. tapo://…, dvrip://…, isapi://…, onvif://…, homekit://…, ring:…"},
]
BY_KEY = {b["key"]: b for b in BRANDS}


def fill(tpl, cam, password=None):
    if not tpl:
        return ""
    pw = cam.get_password() if password is None else password
    user = cam.username or ""
    cred = f"{quote(user, safe='')}:{quote(pw or '', safe='')}@" if user else ""
    ch = max(1, int(cam.channel or 1))
    return tpl.format(cred=cred, host=cam.host, rtsp=cam.rtsp_port or 554, http=cam.http_port or 80, ch=ch,
                      ch0=ch - 1, ch2=f"{ch:02d}", user=quote(user, safe=""), pw=quote(pw or "", safe=""))


def urls_for(cam, password=None):
    """Main, sub and snapshot addresses from the brand preset (empty for ONVIF: the camera tells)."""
    b = BY_KEY.get(cam.brand) or {}
    return fill(b.get("main"), cam, password), fill(b.get("sub"), cam, password), fill(b.get("snap"), cam, password)


def guess_from_mac(mac):
    m = (mac or "").upper()[:8]
    for b in BRANDS:
        if m and m in b.get("mac", []):
            return b["key"]
    return ""


def guess_from_text(text):
    t = (text or "").lower()
    for b in BRANDS:
        if b["key"] in ("onvif", "generic_rtsp", "mjpeg", "usb", "go2rtc"):
            continue
        names = [b["key"], b["label"].split(" ")[0].lower()] + [o.strip().lower() for o in b["oem"].split(",") if o.strip()]
        if any(n and len(n) > 2 and n in t for n in names):
            return b["key"]
    return ""


def public():
    return [{k: v for k, v in b.items() if k != "mac"} | {"has_ir": bool(b.get("ir")), "has_light": bool(b.get("light")),
                                                         "has_siren": bool(b.get("siren"))} for b in BRANDS]


def redact(url):
    """An address without its password, for pages and logs."""
    import re
    return re.sub(r"(://[^:/@\s]+:)[^@/\s]+@", r"\1•••@", re.sub(r"(password=)[^&\s]+", r"\1•••", url or "", flags=re.I))
