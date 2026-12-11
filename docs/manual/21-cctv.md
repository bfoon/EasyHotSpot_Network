---
title: CCTV & video recorder
icon: bi-camera-video
summary: A video recorder for IP cameras of any brand — live view, recording to disks or a NAS, people and vehicle detection with colours, night vision, alarms, search in plain words, floor plans and evidence.
pages: /cctv/
---

The box becomes a network video recorder (NVR). It records your IP cameras to its own disk, a USB or internal
disk, a NAS or a Windows share. It shows them live in the browser and in the **EasyHotSpot app**, finds people and
vehicles and the colours they wear, raises alarms when it is armed, and makes evidence a court can check.

## Turn CCTV on and add the first camera {#cctv-on}
<!-- pages: /system/modules/ /cctv/ /cctv/cameras/ · keys: cctv camera nvr dvr video recorder turn on module ip camera security cameras surveillance -->

1. Open [[System › Modules]] and switch on **CCTV & video recorder**, then press **Apply**: the recorder service
   (`ehs-nvr`) starts.
2. Open [[CCTV › Cameras]] and press **Find cameras on the network**. Every ONVIF camera answers; cameras on the
   box's networks that only speak RTSP are found by their ports.
3. Press **Add** next to a camera, type its user name and password, and press **Test the camera**. The box asks the
   camera for its streams (ONVIF), checks them and shows a picture. Give it a name and press **Add**.

Recording starts within a few seconds. Open [[CCTV › Live view]] to watch it.

> **Tip:** Put cameras on their own network (a VLAN or a separate switch port of the box) and turn off their cloud
> features in the camera's own settings. The box records them without the internet.

## Cameras of every brand {#cctv-brands}
<!-- pages: /cctv/cameras/ · keys: brand hikvision dahua reolink axis uniview tapo amcrest lorex annke ezviz imou hanwha wisenet bosch vivotek foscam milesight ubiquiti unifi swann xmeye dvr usb webcam rtsp onvif mjpeg go2rtc -->

- **Any ONVIF camera** (Profile S or T) works without a preset: the box asks it for its streams, its picture, its
  night vision, PTZ and relays. Turn ONVIF on in the camera's own settings when it is off.
- **Presets** know the stream addresses of Hikvision (HiLook, Annke…), Dahua (Amcrest, Lorex, IMOU…), Reolink, Axis,
  Uniview, TP-Link Tapo / VIGI, Hanwha (Wisenet), Bosch, Vivotek, Foscam, EZVIZ, Milesight, i-PRO, Sony, Grandstream,
  Swann, XMEye DVRs, eufy, Wyze, MOBOTIX, Avigilon and UniFi Protect (RTSPS).
- **Any stream address**: RTSP, HTTP / MJPEG, HLS, RTMP, and a USB webcam on the box (`/dev/video0`).
- **Special sources** through the streaming engine: Tapo cloud, Dahua DVRIP, Hikvision ISAPI, HomeKit, Ring,
  Nest and others — paste the go2rtc address.
- **An NVR or DVR**: *Add an NVR / DVR* adds all its channels at once.

## Live view {#cctv-live}
<!-- pages: /cctv/ · keys: live view wall grid layout fullscreen tour group ptz talk two way audio zoom snapshot what moves webrtc mse -->

[[CCTV › Live view]] is the video wall.

- Choose **1, 4, 9, 16 or 25** cameras, or a big one with small ones (**1+5**, **1+12**). Keys **1**–**7** do the same,
  **←** / **→** turn the pages, **F** is full screen.
- **Groups** come from each camera's *Group* (e.g. Outside, Shop). **Tour** goes through the pages by itself.
- **Drag** cameras to arrange them. **Double-click** one for the large view: scroll to zoom in, drag to move.
- On each camera: save a picture, **play the last 30 seconds**, bookmark the moment, **PTZ** (pan, tilt, zoom,
  positions), **talk** through its speaker, its **light** and **siren**, and its sound.
- **What moves** draws a box around everything the analyser follows. The orange line under a camera shows how much
  moves.
- Privacy areas are blacked out here too.

Live video comes from the box's **streaming engine** (go2rtc): one connection to each camera however many people
watch. Without it, the wall shows a picture every second. Install it in [[CCTV › CCTV settings]]. **Lowest delay**
uses WebRTC (UDP 8555, opened at Apply for the office networks and the phone tunnel).

## Recording and storage {#cctv-storage}
<!-- pages: /cctv/storage/ /cctv/cameras/ · keys: recording storage disk usb internal nas windows share smb nfs folder retention overwrite days full continuous motion schedule events -->

Each camera records in one of five ways (camera › **Recording**):

| Mode | What is kept |
|---|---|
| Always (24/7) | everything |
| When there is motion | a few seconds before and after any movement |
| Only events that matter | people, vehicles, lines, areas, tampering, sound — not leaves or rain |
| By schedule | always in the hours you paint, on motion the rest of the time |
| Live only | nothing |

[[CCTV › Recording storage]] adds space: a **USB or internal disk** (found by the box; *Erase and prepare* makes a
new disk ready), a **NAS or Windows share** (SMB), an **NFS** export, a **File-server drive** or a **folder**. Each
camera can record to its own disk; when a disk is missing, it records to the default one.

The disk never fills: above its limit (95 % by default) or under its free-space reserve, the **oldest recordings are
overwritten**, except those kept for a case. *Keep recordings (days)* removes older ones earlier. The page says how
many days each disk holds at the current pace.

## Detection, zones and privacy {#cctv-zones}
<!-- pages: /cctv/cameras/ · keys: zones privacy mask sensitive area ignore motion line crossing tripwire loitering area person vehicle animal sensitivity detection colour tamper sound -->

Camera › **Detection & zones**: draw on the picture.

- **Watch this area** — only movement inside counts. Choose *people only* (or vehicles…) to get an event when one
  enters.
- **Ignore movement here** — trees, a busy road, a flag.
- **Privacy** — a sensitive area (a neighbour's window, a till): blacked out in live view, playback and evidence,
  never analysed. *Burn privacy areas into the recordings* (CCTV settings) also blacks it out in the files.
- **Line (tripwire)** — crossing it is an event: both ways, or only towards / against the arrow.
- **No loitering** — someone staying longer than the seconds you set.

The analyser names what moves — **person, vehicle, animal** — and the colours of a person's **top and bottom** and a
vehicle's body. It also sees a camera **covered, sprayed or turned away**, and with *loud sounds* on, shouting or
breaking glass. **Sensitivity** and *smallest moving thing* tune it.

## Night vision {#cctv-night}
<!-- pages: /cctv/cameras/ · keys: night vision infrared ir day night colour black and white sunset sunrise light white light schedule -->

Camera › **Night vision**: *Automatic* (the camera decides), always **colour**, always **infrared**, from **sunset to
sunrise** (from the box's location in CCTV settings), or **between set hours**. The buttons switch it at once. The
box uses ONVIF and, where needed, the maker's own commands (Hikvision, Dahua, Reolink, Axis, Foscam). Cameras with a
**white light** can switch it on when they raise an alarm.

## Arming and alarms {#cctv-arming}
<!-- pages: /cctv/alarms/ · keys: arm disarm armed alarm away home night schedule pin alert telegram photo email siren light cooldown -->

[[CCTV › Arming & alerts]] works like an alarm panel:

- **Disarmed** — cameras record, nothing alarms. **Away** — every armed camera alarms. **Home** — only the cameras
  you mark for Home (e.g. outside). **Night** — the night cameras.
- **Arm by itself**: e.g. *Away* on weekdays 19:00 → 07:00. A mode set by hand lasts as long as you choose, then the
  schedule takes over.
- Each camera chooses what it alarms on (camera › **Alarms**): a person, a vehicle, a line, loitering, a watched area,
  tampering, a loud sound, any movement, going offline. It can also sound its **siren** and switch on its **light**.

An alarm goes to the channels of [[System › Monitoring & alerts]] **with its picture** (a Telegram photo, an email
attachment, a webhook), to the **EasyHotSpot app**, and to every open CCTV page: a sound, and the camera **comes alive**
in a card with *Seen* and *Play back*. One alarm per camera and kind per cool-down (60 s by default).

## Playback and the timeline {#cctv-playback}
<!-- pages: /cctv/playback/ · keys: playback timeline play back recordings speed frame by frame skip events sync cameras download clip mark in out -->

[[CCTV › Playback]] plays up to nine cameras **in step**.

- The **timeline** shows recordings (green), movement (amber), events (orange) and alarms (red marks). **Scroll** to
  zoom from minutes to weeks, **drag** to move, **click** to jump. Hover for a picture of that moment.
- **Space** plays and pauses, **←** / **→** jump 10 s, **,** / **.** go frame by frame, **Shift+←/→** jump between
  events, **−** / **+** change the speed (¼× to 16×). Time without recordings is skipped.
- **In** / **Out** (or **[** and **]**) mark a part; **To evidence** opens it in the studio.
- Save a picture of the moment, or download the original file.

H.265 recordings play in browsers that can; others get a copy made on the fly.

## Search in plain words {#cctv-search}
<!-- pages: /cctv/events/ · keys: search events person red shirt blue trousers car colour white yesterday last night after before between find similar ai describe alarm inbox -->

[[CCTV › Events & search]]: write what you look for.

- *person in a red shirt at the gate last night*
- *white car yesterday after 6pm*
- *someone loitering by the back door this week*
- *people between 2pm and 4pm*, *loud noise*, *camera covered*, *alarms today*

The words you typed are shown as filters (what, top, bottom, colour, camera, when). The colour swatches, kinds,
cameras and dates do the same by clicking. Results show the close-up of the person or vehicle, best matches first.

Open an event for its picture, what the box saw, **Play**, **Seen**, **False alarm**, a note, **Similar** (the same
look on every camera) and **To evidence**. With the AI assistant set up, **Describe with AI** writes what the picture
shows, so you can search for anything: *backpack*, *white pickup*, *climbing*.

## Floor plans {#cctv-plans}
<!-- pages: /cctv/plans/ · keys: floor plan map building floor layout place cameras field of view cone direction click camera live -->

[[CCTV › Floor plans]]: add a picture or PDF of each floor (or a blank grid), press **Arrange** and drag the cameras
from the list onto the plan. Drag the black handle to aim a camera and set how far it sees, the yellow one to set how
wide; double-click to write a room name. **Save**.

Click a camera on the plan and its live video opens right there. Cones light up when a camera sees movement and the
camera flashes red on an alarm. **All cameras of this floor live** puts them side by side.

## Evidence studio {#cctv-evidence}
<!-- pages: /cctv/studio/ · keys: evidence studio case exhibit police court export clip redact blur pixelate face number plate enhance zoom chain of custody hash sha256 report pdf package integrity tamper verify -->

[[CCTV › Evidence studio]] keeps **cases**. From Playback or an event press **To evidence**, choose the case (or a new
one), and the editor opens:

1. Play to the moment; **Start here** / **End here** choose the part (or choose *Still picture*).
2. Draw **Blur**, **Pixelate** or **Black out** over faces, number plates or bystanders. *Keyframe here* lets a blur
   follow someone: move the box at a later moment and it travels between the two.
3. **Highlight + note** draws a yellow box and a caption for the moments you choose. **Zoom area** enlarges a part.
4. **Enhance**: brightness, contrast, colour, shadows, sharpen, reduce noise, black and white.
5. The date and time, the case number and the camera are burned in. **Make the exhibit**.

The box makes the exhibit from the **original recordings, which are never changed**. Every recording is hashed when
it is written and **chained** to the one before it with the box's secret key. Before making an exhibit the box
checks the chain and re-hashes the files: the exhibit shows **verified** or lists the problem. The exhibit gets its
own SHA-256, and recordings used by an open case are **kept** until the case is closed.

Each case has a **chain of custody**: who opened, viewed, made, downloaded or removed what, each line hash-linked to
the one before. **Report** makes the PDF (case, exhibits, hashes, integrity, custody). **Package** makes one ZIP with
the report, the exhibits (optionally the originals), `manifest.json`, `SHA256SUMS.txt`, how to verify, and a page
that plays everything offline.

Camera › **Tools** › *Check the recordings* verifies any period by hand.

## CCTV on the phone {#cctv-phone}
<!-- pages: /cctv/ /link/ · keys: phone app mobile cctv live alarms arm disarm android iphone notifications -->

In the **EasyHotSpot app** (System › Phone app & tunnel), *More › Cameras* shows every camera live (smooth video or
pictures for slow links), the events with their pictures, arming and disarming, and alarms as notifications while
the app runs. Everything goes through the private tunnel: the cameras are never opened to the internet.

## CCTV settings and roles {#cctv-settings}
<!-- pages: /cctv/settings/ /system/users/ · keys: cctv settings go2rtc streaming engine install ai model detection mobilenet yolo opencv guard role operator pin location ai captions privacy burn -->

[[CCTV › CCTV settings]]:

- **Streaming engine**: install or update go2rtc (one small program from its GitHub release).
- **Detection**: the best available, an AI model, the built-in people finder, or motion only. *Download the AI
  model* adds MobileNet-SSD (people, vehicles, animals); a YOLO ONNX file in `/var/lib/easyhotspot/cctv/models/` is
  used when present.
- **Recording**: seconds kept before and after events, file length, how long events are kept.
- **Alarms**: the channels, pictures, sounds in the browser, the cool-down, a **PIN** to disarm.
- **AI descriptions** of alarms or of every person / vehicle (counted against the AI's daily budget).
- The box's **location** (sunset and sunrise) and the text of evidence reports.

Give guards the role **CCTV & alarms only** ([[System › Users & roles]]): they see the cameras, playback, events,
floor plans, evidence and arming — nothing else of the box. Read-only accounts can watch.

Terminal: `systemctl status ehs-nvr` shows the recorder; `journalctl -u ehs-nvr` its log.
