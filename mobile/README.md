# EasyHotSpot app (Flutter)

Manage and monitor your EasyHotSpot boxes from your phone, over a private WireGuard tunnel:

- **Home**: who is online, sales today and this month, internet links, alerts, Shield, printing.
- **Clients**: who is connected and how fast; disconnect someone.
- **Sell**: make vouchers, record the sale and send the codes by WhatsApp or SMS; check a code.
- **Alerts**: the box's alerts. New ones pop up while the app is open.
- **More**: Shield incidents (block or unblock), print jobs waiting (print or cancel), switch modules
  on or off, Apply, Reboot.

One app manages many boxes, for installers and ISPs.

**Adding a box** — the scanner reads the pairing QR inside a framed viewfinder (torch and camera switch at
the top). If the camera is refused it says so and offers *Open settings*; with no camera at all, use
**From a photo** (a screenshot of the QR) or **Paste code** (an `ehslink:` code already on the clipboard is
used straight away). Before anything is saved the app shows what the code gives: the box, full control or
view only, and the paths it can use.

**Manage the hotspot** (1.3)
- **Home** — live internet traffic (down/up, every 4 s), who uses the most right now, CPU / memory / disk rings.
- **Clients** — tap anyone: time left, usage, device maker; add time (+30 min, +1 hour, +1 day, any), set a speed,
  give free access (VIP), disconnect, or block the device.
- **Sell** — after a sale, **Voucher cards**: branded cards with a QR that logs the customer straight in on the
  portal; share them as a picture on WhatsApp. **Check a voucher** can disable it, enable it or add time.
- **More → Manage your hotspot** — sales report (7/30/90 days, best day, by plan), plans & prices (change a price,
  pause a plan), devices (blocked and free access), login page (announcement banner with a live preview, free
  trial), network tools (ping, route, DNS run on the box).

View-only phones see all of it but can't change anything.

**Chat sounds** — a new file server chat message plays the phone's notification sound (and vibrates) wherever you are
in the app, with a banner to open it; a softer note in the chat on screen; a notification while the app is in the
background (Android 13+ asks once). The bell in the chat list turns it off. Silent mode is respected.

**App lock** — Settings → App lock asks for the phone's fingerprint, face or PIN when the app opens and
after two minutes in the background. The keys never leave the phone: secure storage, no cloud backup.

## The tunnel

Pair the phone on the box: **System → Phone app & tunnel → Pair a phone**, then scan the QR code in the
app. The phone gets its own WireGuard key. Its app token works only through its own tunnel, so a stolen
token is useless.

The app tries each path and keeps the first one where the box really answers:

1. the **office network** (the phone is on the box's LAN),
2. the **internet, directly** (public address, or a port the box opened on the ISP router with
   UPnP / NAT-PMP),
3. a **relay**: your own `ehs-relay` on a VPS, or TapTap. The relay only copies encrypted packets.

When the phone changes network (Wi-Fi ↔ mobile data), the app finds a path again by itself. A watchdog
checks the WireGuard handshake and the box every 15 seconds; tap the tunnel pill at the top of a box to see
the live path, handshake, traffic and path changes.

On Android the tunnel is the app's own plugin, `plugins/ehs_tunnel`, on the official WireGuard library
(`com.wireguard.android:tunnel`, 16 KB page-size ready). Every tunnel failure comes back to the app as a
message — never a crash. The first time, the app explains the VPN before Android's own "Connection
request" dialog; only traffic for the box goes through the tunnel.

**iPhone**: an app needs Apple's Network Extension entitlement to run its own VPN. Until you set that up in
Xcode, install the free **WireGuard** app, scan the *WireGuard* QR code on the pairing page, and switch it
on. The EasyHotSpot app then works through it.

## Build

On GitHub with no Flutter on your computer: push the repository. **Actions → EasyHotSpot mobile app**
builds an APK; download it from *Artifacts* or from the `app-v…` release.

On your computer, with Flutter 3.24 or newer and Java 21:

```bash
cd mobile
flutter create --org gm.easysolutions --project-name easyhotspot_app --platforms android,ios .
python3 tool/configure_platforms.py
flutter pub get
python3 tool/fix_plugins.py              # raises any old plugin's compileSdk (safety net)
flutter run
```

`configure_platforms.py` also installs the logo (launcher icon, Android 13 themed icon, splash screen on
Android and iPhone) from `branding/`. To change the logo, edit the SVGs in `branding/` and render the PNGs
again (see `branding/README.md`).

## Release key (do this once)

Android only installs an update over the app if both are signed with the same key. Without your own key,
every GitHub build uses a throw-away key, and phones must uninstall the old app first.

```bash
bash mobile/tool/make_keystore.sh
```

It makes `easyhotspot-release.jks` and prints four values. Add them on GitHub as repository secrets
(**Settings → Secrets and variables → Actions**): `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`,
`ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD`. Keep the `.jks` file and password backed up offline — every
future update must be signed with it.

Each build's number is the GitHub run number, so a newer APK always installs as an update.
