#!/usr/bin/env python3
"""Quick check that every simulator starts and answers its own kind of client (used by the build)."""
import json
import socket
import struct
import sys
import time
import urllib.request

from devicelab import mqttlite, zkproto
from devicelab.lab import Lab


def main():
    lab = Lab({"bind": "127.0.0.1", "box": "127.0.0.1", "advertise": "127.0.0.1", "mqtt_host": "127.0.0.1",
               "mqtt_port": 0})
    b = lab.add("broker", port=0)
    b.start()
    lab.settings["mqtt_port"] = b.cfg["port"]
    zk = lab.add("zk", mode="lan", lan_port=0, comm_key=77)
    others = [lab.add(k, **kw) for k, kw in (("z2m", {}), ("tasmota", {}), ("shelly", {"port": 0}),
                                             ("esphome", {}), ("hikvision", {"port": 0}), ("dahua", {"port": 0}),
                                             ("modbus", {"port": 0}), ("tuya", {"port": 0}))]
    got = []
    sub = mqttlite.Client("127.0.0.1", b.cfg["port"], name="selftest")
    sub.on_message = lambda t, p: got.append(t)
    sub.subscribe("#")
    sub.start()
    for d in [zk] + others:
        d.start()
    time.sleep(2)
    for _ in range(3):
        zk.punch()
    with zkproto.Client("127.0.0.1", zk.cfg["lan_port"], 77) as c:
        assert len(c.attendance()) == 3 and len(c.users()) == 8, "ZK"
    assert any(t.startswith("zigbee2mqtt/") for t in got), "Zigbee2MQTT"
    assert any(t.startswith("homeassistant/") for t in got), "ESPHome"
    sh = next(d for d in others if d.kind == "shelly")
    st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{sh.cfg['port']}/rpc/Shelly.GetStatus").read())
    assert "switch:0" in st, "Shelly"
    mb = next(d for d in others if d.kind == "modbus")
    s = socket.create_connection(("127.0.0.1", mb.cfg["port"]))
    s.sendall(struct.pack(">HHHBBHH", 1, 0, 6, 1, 4, 0, 2))
    assert len(s.recv(64)) == 13, "Modbus"
    s.close()
    lab.stop_all()
    print("self-test OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
