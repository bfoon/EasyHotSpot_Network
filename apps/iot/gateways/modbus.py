"""Modbus TCP: energy meters, solar inverters, generator controllers, UPS, PLCs.  A small client (no library):
read holding / input registers and coils, write a coil.

Each line of the gateway's register list makes a reading of a thing:
    {"thing": "Generator", "unit": 1, "fc": 3, "address": 40, "type": "u16", "scale": 0.1, "prop": "voltage"}"""
import logging
import socket
import struct

from ..services import signals
from . import GatewayError, Worker

log = logging.getLogger("ehs.iot")
SIZES = {"u16": 1, "s16": 1, "u32": 2, "s32": 2, "f32": 2}


class Modbus:
    def __init__(self, host, port=502, timeout=4):
        self.host, self.port, self.timeout = host, port, timeout
        self.tid = 0
        self.sock = None

    def __enter__(self):
        try:
            self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as e:
            raise GatewayError(f"cannot reach {self.host}:{self.port} ({e})") from None
        return self

    def __exit__(self, *a):
        if self.sock:
            self.sock.close()

    def _call(self, unit, pdu):
        self.tid = (self.tid + 1) & 0xFFFF
        self.sock.sendall(struct.pack(">HHHB", self.tid, 0, len(pdu) + 1, unit) + pdu)
        head = self._read(7)
        _, _, length, _ = struct.unpack(">HHHB", head)
        body = self._read(length - 1)
        if body[0] & 0x80:
            raise GatewayError(f"Modbus error {body[1]} from unit {unit}")
        return body

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise GatewayError("the device closed the connection")
            buf += chunk
        return buf

    def read(self, unit, fc, address, count):
        body = self._call(unit, struct.pack(">BHH", fc, address, count))
        data = body[2:2 + body[1]]
        if fc in (1, 2):
            return [bool(data[i // 8] >> (i % 8) & 1) for i in range(count)]
        return list(struct.unpack(f">{len(data) // 2}H", data))

    def write_coil(self, unit, address, on):
        self._call(unit, struct.pack(">BHH", 5, address, 0xFF00 if on else 0))


def decode(words, typ, scale=1.0):
    if typ == "u16":
        v = words[0]
    elif typ == "s16":
        v = struct.unpack(">h", struct.pack(">H", words[0]))[0]
    elif typ in ("u32", "s32", "f32"):
        raw = struct.pack(">HH", words[0], words[1])
        v = struct.unpack({"u32": ">I", "s32": ">i", "f32": ">f"}[typ], raw)[0]
    else:
        v = words[0]
    v = v * float(scale or 1)
    return round(v, 3) if isinstance(v, float) else v


class ModbusWorker(Worker):
    def __init__(self, gw):
        super().__init__(gw)
        self.interval = max(2, int(gw.cfg("interval") or 10))

    def poll(self):
        regs = self.gw.cfg("registers") or []
        if not self.gw.host or not regs:
            raise GatewayError("add the address and the registers to read")
        things = {}
        with Modbus(self.gw.host, self.gw.port or 502) as mb:
            for r in regs:
                fc = int(r.get("fc") or 3)
                typ = r.get("type") or "u16"
                count = 1 if fc in (1, 2) else SIZES.get(typ, 1)
                vals = mb.read(int(r.get("unit") or 1), fc, int(r.get("address") or 0), count)
                v = vals[0] if fc in (1, 2) else decode(vals, typ, r.get("scale") or 1)
                things.setdefault(r.get("thing") or self.gw.name, {})[r.get("prop") or f"reg{r.get('address')}"] = v
        for name, props in things.items():
            signals.ingest(self.gw, f"modbus:{self.gw.host}:{name}", props, name=name, info={"via": "Modbus TCP"})


def command(thing, cmd, value=None):
    gw = thing.gateway
    coil = (thing.config or {}).get("coil")
    if coil is None or cmd not in ("on", "off"):
        raise GatewayError("set the coil to write in the device's settings (config: coil, unit)")
    with Modbus(gw.host, gw.port or 502) as mb:
        mb.write_coil(int((thing.config or {}).get("unit") or 1), int(coil), cmd == "on")
    return f"{thing.name}: {cmd}"
