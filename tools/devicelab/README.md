# EHS Device Lab

The hardware, without the hardware. The lab pretends to be attendance machines, door controllers and IoT
gateways, so you can test an EasyHotSpot box and train people on it. You can also show customers what Sense
does before anything is bought.

It runs on **Windows, Linux and macOS** using only Python's standard library. The ready-made builds need nothing
at all.

| Simulated | Models | How the box hears it |
|---|---|---|
| ZKTeco attendance machines | K40, MB460, SpeedFace-V5L, uFace 800, iClock 680, ProFace X | push to `/iclock/` (ADMS, port 8081) **and/or** TCP 4370 (the box connects; Comm Key supported) |
| Hikvision terminals | DS-K1T671M, DS-K1T341AMF, DS-K2604T (4 doors) | ISAPI event stream with digest login, remote door opening |
| Dahua terminals | ASI7213X-T1, ASI6214S, ASC1202C-D (2 doors) | eventManager stream with digest login, remote door opening |
| Zigbee2MQTT bridge | Aqara door / motion / leak / vibration / button, Heiman smoke / gas / SOS / siren, Sonoff climate / relay, Tuya plug, Yale lock | MQTT (bridge/devices, states, availability, `/set` commands) |
| Tasmota | Sonoff S31 (energy), TH16 (temperature), Basic | MQTT (tele / stat / cmnd) |
| Shelly | Plus 1PM, Pro 1PM | HTTP RPC (`/rpc/...`) and MQTT (Gen2) |
| ESPHome | gate controller, generator monitor | MQTT with Home Assistant discovery |
| ESP32 on a webhook | gate & electric fence, tank & pump | calls the box's webhook; takes `?cmd=` commands back |
| Modbus TCP | Eastron SDM120 meter, generator controller | registers (FC 1 / 3 / 4 / 5) |
| Tuya cloud | a Smart Life account with sensors, a plug and a siren | signed OpenAPI (the box's Tuya gateway, data centre "custom") |
| MQTT broker | built in | for a bench without a box or mosquitto |

## Run it

* **Windows:** `ehs-devicelab.exe` opens the window. `ehs-devicelab-cli.exe` is the same program in a terminal.
* **Linux:** `chmod +x ehs-devicelab && ./ehs-devicelab`
* **From source:** `python ehs_devicelab.py` (Python 3.8+). On Linux the window needs `python3-tk`.

The builds come from GitHub Actions (`.github/workflows/devicelab.yml`, release `devicelab-v<version>`). The source
can also be downloaded from the box: **Sense › Device Lab**.

## With a box

1. On the box, open **Sense › Device Lab**. Press **Lab file with one of everything**.
2. In the lab, press **Open a box file…**, then **Start all**. The file holds the box's address, its MQTT user and
   password, and a webhook token.
3. On the box:
   * add the **MQTT** gateway (empty address). Zigbee, Tasmota, Shelly and ESPHome devices then appear under
     Devices by themselves;
   * use **Attendance › Add a machine**. *Find it on the network* finds the simulated machines. *It calls the box*
     with **Wait for it** pairs the push machines;
   * for Hikvision, Dahua, Shelly HTTP, Modbus and Tuya, add a gateway. The lab shows each device's address and
     login.
4. Set **Things happen by themselves every N s**, or press the buttons: open doors, punch, raise smoke, cut the
   fence, press panic.

## Without a window

```
ehs-devicelab demo --box 192.168.10.1 --mqtt-user ehs --mqtt-pass SECRET --hook TOKEN --traffic 20
ehs-devicelab run --config ehs-devicelab-box.json --traffic 20        # the lab file from the box
ehs-devicelab zk --box 192.168.10.1 --count 3 --model MB460           # three attendance machines
ehs-devicelab zk --mode lan --lan-port 4370 --comm-key 1234           # one the box reaches on TCP 4370
ehs-devicelab broker --port 1883                                       # just an MQTT broker
ehs-devicelab probe 192.168.1.201 --key 0 --live                      # check a REAL ZKTeco machine
ehs-devicelab models
```

In the terminal mode, type `help`, `list`, `do 3 punch:face` or `punch 1 5 finger`.

## Notes

* Ports: attendance machines listen on 4370 (4371, … for the next machines), Hikvision on 8010, Dahua on 8020,
  Shelly on 8030, the ESP32 on 8040, Modbus on 5020 and Tuya on 8099. Port 0 means any free port. Real devices use
  80 / 502, which need administrator rights on Linux.
* `devicelab/zkproto.py` is the same file as the box's `apps/iot/gateways/zkproto.py`, and a test keeps them equal.
  The box's tests run its gateways against these simulators over real sockets (`tests/test_iot_lab.py`).
* `python selftest.py` checks that every simulator starts and answers.
