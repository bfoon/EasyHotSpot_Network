# EasyHotSpot app (Flutter)

Manage and monitor your EasyHotSpot boxes from your phone, over a private WireGuard tunnel:

- **Home**: who is online, sales today and this month, internet links, alerts, Shield, printing.
- **Clients**: who is connected and how fast; disconnect someone.
- **Sell**: make vouchers, record the sale and send the codes by WhatsApp or SMS; check a code.
- **Alerts**: the box's alerts. New ones pop up while the app is open.
- **More**: Shield incidents (block or unblock), print jobs waiting (print or cancel), switch modules
  on or off, Apply, Reboot.

One app manages many boxes, for installers and ISPs.

## The tunnel

Pair the phone on the box: **System → Phone app & tunnel → Pair a phone**, then scan the QR code in the
app. The phone gets its own WireGuard key. Its app token works only through its own tunnel, so a stolen
token is useless.

The app tries each path and keeps the first one where the box really answers:

1. the **office network** (the phone is on the box's LAN),
2. the **internet, directly** (public address, or a port the box opened on the ISP router with
   UPnP / NAT-PMP),
3. a **relay**: your own `ehs-relay` on a VPS, or TapTap. The relay only copies encrypted packets.

When the phone changes network (Wi-Fi ↔ mobile data), the app finds a path again by itself.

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
python3 tool/fix_plugins.py              # raises old plugins' compileSdk (wireguard_flutter)
flutter run
```
