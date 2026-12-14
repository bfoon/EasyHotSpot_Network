"""EHS Talk: the call server's files (only the ones Talk owns), its status, and its call log."""
import os
import re
import subprocess
import time

ETC = "/etc/asterisk"
OWNED = ("pjsip.conf", "extensions.conf", "http.conf", "rtp.conf", "cdr.conf", "cdr_custom.conf")
# modules.conf is the agent's own, never the web app's (it decides what code the call server loads): the package's
# defaults, minus chan_sip.  Asterisk 18 and 20 — Ubuntu 22.04 and 24.04 — still ship the old SIP driver and load it;
# it takes the "sip" WebSocket protocol, so the PJSIP WebSocket transport the EHS Talk apps sign in through declines
# to load: every app got "403 Forbidden", every call "488", and no call went through (found in the field, reproduced
# on Asterisk 20.6).  It also fights PJSIP for UDP 5060, which desk phones use.
MODULES_CONF = """; Written by the EasyHotSpot agent (EHS Talk) — changes are overwritten.
; As the asterisk package loads its modules, except chan_sip: it takes the WebSocket the EHS Talk apps sign in through.
[modules]
autoload=yes
noload => chan_sip.so
noload => pbx_gtkconsole.so
noload => pbx_kdeconsole.so
noload => app_intercom.so
noload => chan_modem.so
noload => chan_modem_aopen.so
noload => chan_modem_bestdata.so
noload => chan_modem_i4l.so
noload => chan_capi.so
load => res_musiconhold.so
noload => chan_alsa.so
noload => chan_console.so
noload => chan_oss.so
noload => cdr_sqlite.so
noload => app_directory_odbc.so
noload => res_config_odbc.so
noload => res_config_pgsql.so

[global]
"""
WS_MODULE = "res_pjsip_transport_websocket.so"
WS_FIX_EVERY = 600              # restart the call server for the apps' WebSocket at most every 10 minutes
CDR = "/var/log/asterisk/cdr-custom/ehs.csv"
RELOAD = {"pjsip.conf": "module reload res_pjsip.so", "extensions.conf": "dialplan reload",
          "http.conf": "module reload http", "rtp.conf": "module reload res_rtp_asterisk.so",
          "cdr.conf": "module reload cdr", "cdr_custom.conf": "module reload cdr_custom.so"}
CONTACT_RE = re.compile(r"^\s*Contact:\s+(\d+)/(\S+)\s+\S+\s+(\S+)")


def _is_dry(self):
    from .core import RecordingRunner
    return isinstance(self.runner, RecordingRunner)


def _cli(cmd, timeout=15):
    try:
        r = subprocess.run(["asterisk", "-rx", cmd], capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def ensure_modules():
    """modules.conf as MODULES_CONF.  True when it had to be written."""
    path = os.path.join(ETC, "modules.conf")
    try:
        with open(path) as f:
            if f.read() == MODULES_CONF:
                return False
    except OSError:
        pass
    tmp = path + ".ehs-new"
    try:
        os.makedirs(ETC, exist_ok=True)
        with open(tmp, "w") as f:
            f.write(MODULES_CONF)
        os.chmod(tmp, 0o640)
        try:
            import grp
            os.chown(tmp, 0, grp.getgrnam("asterisk").gr_gid)
        except (KeyError, ImportError, PermissionError):
            pass
        os.replace(tmp, path)
    except OSError as e:                                # never stops the call server's own files from going in
        import logging
        logging.getLogger("ehs.agent").warning("talk: modules.conf not written: %s", e)
        return False
    return True


def ws_running():
    """Can the apps sign in: is the PJSIP WebSocket transport loaded and running?"""
    rc, out = _cli(f"module show like {WS_MODULE}", timeout=5)
    return rc == 0 and WS_MODULE in out and "Not Running" not in out


def active_calls():
    rc, out = _cli("core show channels count", timeout=5)
    m = re.search(r"(\d+) active call", out or "")
    return int(m.group(1)) if rc == 0 and m else None


def free_websocket(self, now=None):
    """chan_sip holds the apps' WebSocket.  Unloading it and loading the PJSIP transport is not enough — the apps can
    then sign in, but the call server can't ring them (503: tested on Asterisk 20.6) — so restart it, now without
    chan_sip.  Only when no call is going on, at most every WS_FIX_EVERY seconds."""
    now = now or time.time()
    st = self.state.setdefault("talk", {})
    if now - (st.get("ws_fix_at") or 0) < WS_FIX_EVERY:
        return "waiting: restarted less than 10 minutes ago"
    calls = active_calls()
    if calls:
        return f"waiting for {calls} call{'s' if calls != 1 else ''} to end"
    st["ws_fix_at"] = now
    try:
        self._save()
    except Exception:
        pass
    self.runner.run("systemctl reset-failed asterisk 2>/dev/null; systemctl restart asterisk", timeout=90)
    return "restarted"


def cmd_talk_apply(self, files):
    """Write the call server's files (only those Talk owns) and reload what changed."""
    if not isinstance(files, dict) or not files:
        raise ValueError("files: a non-empty object")
    for name, content in files.items():
        if name not in OWNED:
            raise ValueError(f"not a Talk file: {name!r}")
        if not isinstance(content, str) or len(content) > 4_000_000:
            raise ValueError(f"{name}: text, at most 4 MB")
    if _is_dry(self):
        self.state.setdefault("talk", {})["files"] = dict(files)
        return {"written": sorted(files), "reloaded": sorted(files)}
    changed = []
    os.makedirs(ETC, exist_ok=True)
    modules = ensure_modules()                          # before any start: chan_sip must never load again
    for name, content in files.items():
        path = os.path.join(ETC, name)
        try:
            with open(path) as f:
                if f.read() == content:
                    continue
        except OSError:
            pass
        tmp = path + ".ehs-new"
        with open(tmp, "w") as f:
            f.write(content)
        os.chmod(tmp, 0o640)
        try:
            import grp
            os.chown(tmp, 0, grp.getgrnam("asterisk").gr_gid)
        except (KeyError, ImportError, PermissionError):
            pass
        os.replace(tmp, path)
        changed.append(name)
    reloaded = []
    rc, _ = _cli("core show version", timeout=5)
    started, ws, fix = False, None, None
    if rc == 0:                                         # running: reload only what changed
        for name in changed:
            if _cli(RELOAD[name])[0] == 0:
                reloaded.append(name)
        ws = ws_running()
        if not ws:                                      # the apps can't sign in: free their WebSocket
            fix = free_websocket(self)
    else:
        # Not running: start it — also when no file changed. Found in the field: the call server stopped (a crash,
        # memory running out, a boot before its files existed) and stayed down for good, because a start only
        # happened when a file changed — and the files never changed again.
        self.runner.run("systemctl reset-failed asterisk 2>/dev/null; systemctl enable --now asterisk")
        started = True
    return {"written": changed, "reloaded": reloaded, "running": rc == 0, "started": started,
            "modules": modules, "ws": ws, "ws_fix": fix}


def cmd_talk_status(self):
    """Who is signed in (number → where) and the calls going on."""
    if _is_dry(self):
        return {"running": True, "ws": True, "contacts": self.state.get("talk", {}).get("contacts", {}), "calls": []}
    rc, out = _cli("pjsip show contacts", timeout=8)
    if rc != 0:
        return {"running": False, "ws": False, "contacts": {}, "calls": []}
    contacts = {}
    for line in out.splitlines():
        m = CONTACT_RE.match(line)
        if m:
            uri = m.group(2)
            contacts.setdefault(m.group(1), []).append({"app": "transport=ws" in uri or ".invalid" in uri,
                                                        "status": m.group(3)})
    calls = []
    _rc, chans = _cli("core show channels concise", timeout=8)
    for line in chans.splitlines():
        f = line.split("!")
        if len(f) >= 12 and f[0].startswith("PJSIP/"):
            calls.append({"channel": f[0], "context": f[1], "exten": f[2], "state": f[4], "caller": f[7],
                          "seconds": int(f[11]) if f[11].isdigit() else 0, "bridged": f[12] if len(f) > 12 else ""})
    return {"running": True, "ws": ws_running(), "contacts": contacts, "calls": calls, "at": time.time()}


def cmd_talk_cdr_take(self):
    """The calls logged since last time (the file starts again empty)."""
    if _is_dry(self):
        text = self.state.get("talk", {}).pop("cdr", "")
        return {"text": text}
    try:
        part = CDR + ".taking"
        os.replace(CDR, part)
    except FileNotFoundError:
        return {"text": ""}
    with open(part, errors="replace") as f:
        text = f.read(4_000_000)
    os.remove(part)
    return {"text": text}


COMMANDS = {k: v for k, v in dict(globals()).items() if k.startswith("cmd_talk_")}
LOCK_FREE = {"talk_status", "talk_cdr_take"}
OWN = {"talk_apply": "talk"}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
