"""ehs-fleet: the one door where trackers call in (TCP, every language of protocols.py on the same port).

A tracker is let in by its number (IMEI): who is not in the garage is written on the list of strangers and hung up on. The door
knows nothing else and can do nothing else; what comes in is a place, never an order."""
import asyncio
import logging
import signal
import time
from concurrent.futures import ThreadPoolExecutor

from django.core.cache import cache
from django.db import close_old_connections
from django.utils import timezone

from . import protocols as P

log = logging.getLogger("ehs.fleet")
MOST, PER_IP, QUIET = 1500, 300, 1500                             # connections, from one address (a phone company is one), seconds of silence


class Door:
    def __init__(self):
        self.live, self.ips, self.pool, self.running = {}, {}, ThreadPoolExecutor(4), True

    # ---------------------------------------------------------- in threads: the database
    def _in(self, rows, kind):
        from . import intake
        close_old_connections()
        try:
            v = None
            for imei, fix in rows:
                try:
                    v = intake.take(imei, fix, kind)
                except Exception:                                  # noqa: BLE001 — one odd place does not hang up on the rest
                    log.exception("tracker %s", imei)
            return str(v.pk) if v else ""
        finally:
            close_old_connections()

    def _orders(self, ids):
        """What is to be told to those who are here. Whether a vehicle may be stopped is looked at now, not when it was asked."""
        from .models import Order
        from .stop import may_stop
        close_old_connections()
        out, now = [], timezone.now()
        try:
            Order.objects.filter(status="wait", created__lt=now - timezone.timedelta(minutes=10)).update(status="no", note="The tracker was not connected within ten minutes.")
            for o in Order.objects.filter(status="wait", vehicle__in=ids).select_related("vehicle"):
                why = may_stop(o.vehicle) if o.what == "stop" else ""
                text = o.vehicle.stop_cmd if o.what == "stop" else o.vehicle.go_cmd
                if why or not text:
                    Order.objects.filter(pk=o.pk).update(status="no", note=(why or "There is no command set for it.")[:160])
                elif Order.objects.filter(pk=o.pk, status="wait").update(status="sent", note=""):
                    out.append((str(o.vehicle_id), o.vehicle.tracker, text, str(o.pk)))
            return out
        finally:
            close_old_connections()

    def _lost(self, pk):
        from .models import Order
        close_old_connections()
        Order.objects.filter(pk=pk).update(status="no", note="This tracker cannot be told anything over this line.")

    # ---------------------------------------------------------- the line
    async def talk(self, reader, writer):
        ip = (writer.get_extra_info("peername") or ("?",))[0]
        if len(self.live) >= MOST or self.ips.get(ip, 0) >= PER_IP:
            writer.close()
            return
        self.ips[ip] = self.ips.get(ip, 0) + 1
        t, loop, me = P.Talk(), asyncio.get_running_loop(), object()
        self.live[me] = {"w": writer, "t": t, "v": ""}
        try:
            wait = 30
            while True:
                data = await asyncio.wait_for(reader.read(4096), wait)
                if not data:
                    break
                rows = t.feed(data)
                if rows:
                    v = await loop.run_in_executor(self.pool, self._in, rows, t.kind)
                    if any(f is None for _i, f in rows):
                        t.accept(bool(v))
                    if not v:
                        if t.kind == "teltonika" and t.out:
                            writer.write(t.out)
                            await writer.drain()
                        break                                      # a stranger
                    self.live[me]["v"], wait = v, QUIET
                if t.out:
                    out, t.out = t.out, b""
                    writer.write(out)
                    await writer.drain()
                if t.done:
                    break
        except (P.Bad, asyncio.TimeoutError, ConnectionError, OSError) as e:
            log.debug("%s: %s", ip, e)
        except Exception:                                          # noqa: BLE001
            log.exception("line from %s", ip)
        finally:
            del self.live[me]
            self.ips[ip] -= 1
            if not self.ips[ip]:
                del self.ips[ip]
            writer.close()

    async def orders(self):
        n = 0
        while self.running:
            await asyncio.sleep(2)
            n += 1
            here = {x["v"]: x for x in list(self.live.values()) if x["v"]}
            cache.set("fleet:door", {"at": time.time(), "n": len(here)}, 60)
            try:
                rows = await asyncio.get_running_loop().run_in_executor(self.pool, self._orders, list(here)) if here or n % 30 == 0 else []
                for v, imei, text, pk in rows:
                    x = here.get(v)
                    raw = P.order(x["t"].kind, imei, text, n) if x else None
                    if raw is None:
                        await asyncio.get_running_loop().run_in_executor(self.pool, self._lost, pk)
                        continue
                    x["w"].write(raw)
                    await x["w"].drain()
            except Exception:                                      # noqa: BLE001
                log.exception("orders")

    async def serve(self, port, host=None):
        srv = await asyncio.start_server(self.talk, host, port, backlog=200)
        log.info("ehs-fleet listens on %s", port)
        job = asyncio.create_task(self.orders())
        async with srv:
            while self.running:
                await asyncio.sleep(1)
        job.cancel()

    def run(self):
        from .models import FleetSettings
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *a: setattr(self, "running", False))
        asyncio.run(self.serve(FleetSettings.get().port))
