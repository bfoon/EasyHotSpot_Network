"""Gateways: how the box hears things and tells them what to do.

Listeners (one thread each, run by ehs-iot):  mqtt, hikvision, dahua (event streams), shelly, tuya, modbus (polled).
Pushed to the web server:  zkteco (ADMS /iclock/), webhook (/iot/hook/<token>/).
`command(thing, "on")` works from anywhere (web page, automation, phone app)."""
import logging
import threading
import time

from django.db import close_old_connections
from django.utils import timezone

log = logging.getLogger("ehs.iot")


class GatewayError(RuntimeError):
    pass


class Worker(threading.Thread):
    """One gateway's connection, kept up for ever: on an error it waits (5 s, doubling to 2 min) and tries again."""
    interval = 10

    def __init__(self, gateway):
        super().__init__(daemon=True, name=f"iot-{gateway.kind}-{str(gateway.pk)[:6]}")
        self.gw_id = gateway.pk
        self.gw = gateway
        self.version = gateway.updated
        self.stopped = threading.Event()

    def stop(self):
        self.stopped.set()

    def wait(self, secs):
        return self.stopped.wait(secs)

    def status(self, st, note=""):
        from ..models import Gateway
        upd = {"status": st, "status_note": note[:300]}
        if st == "ok":
            upd["last_seen"] = timezone.now()
        Gateway.objects.filter(pk=self.gw_id).update(**upd)

    def run(self):
        backoff = 5
        while not self.stopped.is_set():
            try:
                self.status("starting")
                self.work()
                backoff = 5
            except Exception as e:                       # noqa: BLE001 — a gateway never stops the others
                log.info("gateway %s: %s", self.gw.name, e)
                self.status("error", str(e))
                self.wait(backoff)
                backoff = min(backoff * 2, 120)
            finally:
                close_old_connections()

    def work(self):
        """Default: poll every `interval` seconds."""
        while not self.stopped.is_set():
            t0 = time.time()
            self.poll()
            self.status("ok", self.note() if hasattr(self, "note") else "")
            close_old_connections()
            self.wait(max(1.0, self.interval - (time.time() - t0)))

    def poll(self):
        raise NotImplementedError


def worker_for(gw):
    k = gw.kind
    if k == "mqtt":
        from .mqtt import MqttWorker
        return MqttWorker(gw)
    if k == "hikvision":
        from .hikvision import HikWorker
        return HikWorker(gw)
    if k == "dahua":
        from .dahua import DahuaWorker
        return DahuaWorker(gw)
    if k == "shelly":
        from .shelly import ShellyWorker
        return ShellyWorker(gw)
    if k == "tuya":
        from .tuya import TuyaWorker
        return TuyaWorker(gw)
    if k == "modbus":
        from .modbus import ModbusWorker
        return ModbusWorker(gw)
    if k == "zklan":
        from .zklan import ZkLanWorker
        return ZkLanWorker(gw)
    return None                                       # zkteco, webhook: they come to us


def command(thing, cmd, value=None):
    """Tell a thing to do something: on, off, toggle, open, lock, unlock, siren, sync, reboot."""
    from ..catalog import KINDS
    gw = thing.gateway
    if gw is None:
        raise GatewayError(f"{thing.name} is not on a gateway")
    k = gw.kind
    if k == "mqtt":
        from .mqtt import command as c
    elif k == "shelly":
        from .shelly import command as c
    elif k == "tuya":
        from .tuya import command as c
    elif k == "hikvision":
        from .hikvision import command as c
    elif k == "dahua":
        from .dahua import command as c
    elif k == "zkteco":
        from .zkteco import command as c
    elif k == "zklan":
        from .zklan import command as c
    elif k == "modbus":
        from .modbus import command as c
    elif k == "webhook":
        from .webhook import command as c
    else:
        raise GatewayError("this gateway cannot send commands")
    allowed = KINDS.get(thing.kind, {}).get("commands")
    if allowed is not None and cmd not in allowed and cmd not in ("siren",):
        log.info("%s: %s is not usual for a %s", thing.name, cmd, thing.kind)
    out = c(thing, cmd, value)
    from ..models import Thing
    if cmd in ("on", "off") and thing.kind in ("switch", "light", "siren"):
        st = dict(thing.state or {}, state=cmd)       # until the device itself says so
        Thing.objects.filter(pk=thing.pk).update(state=st)
    return out or f"{thing.name}: {cmd} sent"
