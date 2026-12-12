---
title: Sense — IoT, access & attendance
icon: bi-broadcast-pin
summary: Sensors, doors, alarms, attendance machines and automations — and the cameras that watch a sensor come up live the moment it trips.
pages: /iot/
---

The box hears your sensors and devices and acts on them. Zigbee door contacts, motion and smoke detectors, Tasmota
and Shelly relays, ESPHome boards, Tuya / Smart Life devices, Hikvision and Dahua door controllers and face
terminals, ZKTeco fingerprint machines, energy meters and anything that can call a web address all land in one
place. They arm with the CCTV. When one trips, **the cameras that watch it come up live on every open screen**, pictures
go to Telegram, and your automations do the rest.

## Turn Sense on {#iot-on}
<!-- pages: /system/modules/ /iot/ · keys: iot sense sensors turn on module mqtt broker zigbee smart home alarm panel -->

1. Open [[System › Modules]] and switch on **Sense: IoT, access & attendance**, then press **Apply**. The IoT
   service (`ehs-iot`) and the box's MQTT broker (`mosquitto`, port 1883) start. Port 8081 opens for attendance
   machines. Both ports open only on the office and management networks.
2. Open [[Sense: IoT & access › Gateways]] and add the ways your devices talk (next tip).
3. New devices appear by themselves under [[Sense: IoT & access › Devices & sensors]] with a dashed border. Give each one
   a name and an area, and say how it alarms.

> **Note:** On the box: `ehs iot status` shows the service, the arm mode, the gateways, the devices and today's
> attendance.

## Gateways: how the box hears things {#iot-gateways}
<!-- pages: /iot/gateways/ · keys: gateway mqtt zigbee2mqtt tasmota shelly esphome home assistant tuya smart life hikvision dahua zkteco modbus webhook esp32 -->

| Gateway | For |
|---|---|
| **MQTT** | Zigbee through **Zigbee2MQTT** (Aqara, Sonoff, Tuya Zigbee, IKEA, Heiman… thousands of models), **Tasmota**, **Shelly**, **ESPHome** / Home Assistant discovery, any JSON topic. Leave the address empty to use the box's own broker. |
| **Hikvision** | Door controllers, face and fingerprint terminals (DS-K…), and the alarm inputs of Hikvision cameras and NVRs. |
| **Dahua** | Door controllers and face terminals (ASI…), and the alarm inputs of Dahua / Amcrest cameras and NVRs. |
| **ZKTeco** | Fingerprint, face and card attendance machines that push to a server (ADMS). |
| **Shelly (HTTP)** | Shelly relays and plugs, read and switched directly, with no cloud and no MQTT. |
| **Tuya / Smart Life** | Every device of a Smart Life account: alarm hubs, door and PIR sensors, smoke, water, SOS, sirens, plugs. |
| **Modbus TCP** | Energy meters, solar inverters, generator controllers, UPS, PLCs. |
| **Webhook** | ESP32 and Arduino sketches, Shelly action URLs, Node-RED, any device that can call a web address. |

The card of each gateway shows whether it is connected and what it last heard. The MQTT gateway also lists the
topics it heard but did not understand. Press **Make a device** next to one to turn it into a sensor or switch.

## Zigbee sensors with Zigbee2MQTT {#iot-zigbee}
<!-- pages: /iot/gateways/ /iot/settings/ · keys: zigbee zigbee2mqtt sonoff dongle aqara coordinator pairing door sensor motion -->

Run Zigbee2MQTT on a small computer with a Zigbee USB stick (or on any server), and point it at the box:

```
mqtt:
  server: mqtt://<the box's address>
  user: ehs
  password: <shown in Sense settings>
```

The user and password are in [[Sense: IoT & access › Sense settings]] (press **show**). The box reads Zigbee2MQTT's device
list, so every paired sensor appears with its maker and model, and its battery and availability are followed.

## Attendance machines (ZKTeco and others) {#iot-zkteco}
<!-- pages: /iot/gateways/ /iot/devices/ /iot/people/ · keys: zkteco attendance machine fingerprint face card adms push iclock cloud server entropia speedface -->

1. On each machine: **Menu › Comm. › Cloud Server Setting**. Set the server address to the box's address and the
   port to **8081** (or 80). Turn the domain name and HTTPS off.
2. Within a minute the machine appears under [[Sense: IoT & access › Devices & sensors]] as *new*. Accept it. You can also set
   the ZKTeco gateway to accept new machines by themselves, from chosen networks only.
3. The box asks for every record the machine holds. Punches arrive within seconds after that. Staff typed on the
   machine are learnt, with their names.
4. To send your staff list to the machines, press **Send staff to the machines** in [[Sense: IoT & access › People & shifts]].

Hikvision and Dahua face terminals count as attendance too: every person they let in is a punch.

## Alarm zones: like an alarm panel {#iot-zones}
<!-- pages: /iot/devices/ /iot/desk/ · keys: arm disarm zone entry perimeter interior 24 hours bypass chime alarm panel home away night -->

The box has one arm mode: **Disarmed**, **Home**, **Away** or **Night**. The CCTV uses the same one, with its schedules and
its PIN. Each device has a zone:

- **Entry door** and **Perimeter** (windows, gates, fences) alarm in Home, Away and Night.
- **Inside** (motion, inner doors) alarm in Away only.
- **24 hours** (smoke, gas, water, panic) always alarm, armed or not.
- **Information only** never alarm by themselves. Automations can still use them.

You can choose other modes for a device. **Bypass 1 h** in a device's card ignores it for an hour, for example a
window left open on purpose. **Chime** plays a soft sound on open screens when a door opens, even when disarmed.

## When a sensor trips, its cameras come up {#iot-cameras}
<!-- pages: /iot/desk/ /iot/incidents/ /iot/devices/ · keys: popup camera live door open alarm show camera floor plan ptz preset picture telegram incident takeover full screen -->

When a device alarms, the box opens an **incident**:

1. It finds the cameras that watch the device. First the cameras linked to it by hand. Then, from the CCTV floor plan,
   the cameras whose field of view covers the spot where the device is placed. Then the nearest cameras on the plan.
   Last, the cameras of the same area (the camera's group).
2. Every open EasyHotSpot page brings those cameras up **live** in a card, with a sound. Critical incidents can
   fill the whole screen (Sense settings).
3. PTZ cameras turn to the device's preset. A picture is taken from each camera and an alarm is put on the
   CCTV timeline, so **Play back** starts at the right moment.
4. One message with all the pictures goes to your alert channels (Telegram, email, webhook).

To place devices on a plan, open [[Sense: IoT & access › Security desk]], choose **Floor plan**, press **Place devices**, pick a
device and click where it is. Upload plans and put the cameras on them in [[CCTV › Floor plans]].

## The security desk {#iot-desk}
<!-- pages: /iot/desk/ · keys: desk dashboard guard control room tiles area floor plan quick actions buttons who is in -->

[[Sense: IoT & access › Security desk]] is the guard's screen. It shows every device by area with its live state, or the floor
plan with the devices and the cameras' fields of view. It also shows the latest incidents, who is in the building,
and the gateways. **Quick actions** are the buttons you add to automations (for example *Open the gate*), and
*Alarm: show all cameras*. Accounts with the role **CCTV & alarms only** see the desk and the incidents too.

## Automations: drag, drop, link {#iot-automations}
<!-- pages: /iot/automations/ · keys: automation rule flow drag drop when if then trigger condition action recipe wait for seconds test -->

Open [[Sense: IoT & access › Automations]]. Pick a ready-made automation or start from nothing. In the editor:

- Drag a **WHEN** block (blue) onto the canvas: a sensor or device, a camera that sees a person or vehicle, a punch
  (late, refused, unknown finger), someone arriving or leaving, a time (sunrise and sunset too), arming, an
  incident, a box alert such as *internet line down*, or a button on the desk.
- Add **IF** blocks (amber): the arm mode, a time window, another device's state, somebody in, darkness. Each has a
  **yes** and a **no** exit.
- Add **THEN** blocks (green): *Show the cameras & alert*, send a message, switch, open or lock a device (back after N
  seconds), camera siren, light, PTZ or bookmark, arm or disarm, **wait**, call a web address, *Ask the AI to look*,
  send the attendance report.
- Link blocks by dragging from the dot on the right of one block to the next block. Click a link to remove it.

A WHEN block on a device can require the state to last: *door open **for 120 seconds***. Waits survive restarts.
**Test now** runs the flow at once and lights up what each block did. Every run is kept with what each block decided.
Texts can use `{thing_name}`, `{area}`, `{value}`, `{person}`, `{camera_name}`, `{late_minutes}` and `{time}`.

## Time attendance {#iot-attendance}
<!-- pages: /iot/attendance/ /iot/people/ · keys: attendance time clock punch late absent hours shift day sheet monthly csv export photo proof buddy punching -->

[[Sense: IoT & access › Attendance]] shows the day sheet for each person: first in, last out, hours, minutes late against their
shift, and who is absent. The punch log lists every punch, refused cards and unknown fingers too.

- **A picture with every punch**: the camera that watches the terminal takes one. Nobody can punch for a friend
  unseen.
- **Wi-Fi clock-in**: add a person's phone address (MAC) and they are clocked in when the phone joins the office
  Wi-Fi, and out when it has been gone for a while. This only applies to people without a terminal punch that day.
  Use the address the phone shows for this network: many phones use a private address per network.
- **Shifts** set the start time, how many minutes count as late, and the working days.
- **Punch by hand**, for a forgotten card, keeps who entered it and why.
- **Month (CSV)** exports one line per person and day for payroll. The morning report can be sent every weekday.

## Commands from the terminal {#iot-cli}
<!-- pages: /system/terminal/ · keys: ehs iot cli terminal command -->

```
ehs iot status | devices | incidents | gateways | attendance
ehs iot open "Main gate"      ehs iot on "Outside lights"      ehs iot arm away
ehs iot sync                  # send the staff to the attendance machines
```
