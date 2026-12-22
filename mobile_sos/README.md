# EHS SOS — the community emergency app

The Android app of the box's **Community emergency (SOS)** module (`apps/panic`). People get it **from the box**:
on the Wi-Fi login page, in the web app (`/sos/`), from the poster's QR code or from TapTap's *Emergency SOS* block —
`http://login.hotspot/sos/app.apk`, a few seconds on the Wi-Fi, no internet, no voucher.

What it adds to the web app: **it keeps listening when the phone is locked in a pocket.** A neighbour presses SOS →
the siren sounds on the alarm volume, the alert shows on the lock screen (full screen where Android allows it) and
can be answered from there — *I'm coming*, *I'm safe*, *I need help*.

## How it works

* **Over the Wi-Fi, always** (`SosNet.java`) — a hotspot before its voucher has no internet, and Android then keeps
  apps on mobile data: requests for the box went out over the phone company and never arrived. The whole app (screens
  and service share one process) is bound to the Wi-Fi whenever there is one, DNS included.
* **Finding the box** — a typed address, the one that worked last time, the Wi-Fi's gateway, what the Wi-Fi says
  about itself (its DHCP server, DNS servers and captive-portal address — `SosNet.hints`), then `login.hotspot` /
  `login.wifi` (every EasyHotSpot box answers those on its own Wi-Fi). All are asked **at once** with a GET of the
  box's pulse (nothing is made on the box), then the app says hello to the first that is the box. On a **MikroTik's
  Wi-Fi** the gateway is the router: the app reads the router's login page, which names the box when the router
  shows the box's portal (a copy carries `EHS_SOS_BASE`, the live hand-off links to `/portal/r/…`), and connects
  there. When nothing is found, **What the app tried** lists every address and what it answered (no answer, name not
  found, refused, a router's page, the box's own refusal with the address it saw) — the box's `/sos/` page shows the
  address to type.
* **In front** (`lib/main.dart`) — every 3 s the box's pulse (`/sos/pulse`, a tiny file nginx answers by itself);
  the feed only when it changed. The big button is held for the box's time (1–5 s); then: what is happening,
  where (GPS, a landmark, typed), a voice note — while the others are alerted.
* **Behind** (`plugins/ehs_sos_guard`, Java) — a foreground service does the same with the screen off (3 s, 5 s with
  the screen off, longer away from the Wi-Fi), with a short wake lock renewed each round. New alerts follow the web
  app's rules (active, someone else's, under 30 minutes, an unanswered check-in): emergencies and warnings play the
  siren (`res/raw/ehs_sos_siren.wav`, the web app's 700 ↔ 1350 Hz sweep) on the **alarm** stream with vibration;
  check-ins, all-clear and information use the phone's own sound; new voice notes are announced. Whatever rings
  first — the app or the service — rings once. It starts again after a restart.
* **Answers from the lock screen** — the notification's buttons post to `/sos/api/alerts/<id>` without opening the app.
* The box shows these phones with an **app** badge (Emergency › Phones): the app says `EHS-SOS/…` in its User-Agent.

## Building

GitHub Actions builds it (`.github/workflows/sos-app.yml`) — no Flutter on your computer. A push to master also
publishes `ehs-sos.apk` and `ehs-sos.json` (version, build, SHA-256) in the release **sos-app**; boxes fetch it
from there (**Emergency › Settings › Get the newest from GitHub**, and once a day by themselves) and check the
SHA-256 before phones get it. You can also upload an APK on that page.

Signing uses the same repository secrets as the other EasyHotSpot apps (`mobile/tool/make_keystore.sh`); without
them each build has a temporary key and phones must uninstall before updating.

By hand: `flutter create --org gm.easysolutions --project-name ehs_sos_app --platforms android .`,
`python3 tool/configure_platforms.py`, `flutter pub get`, `flutter build apk --release --target-platform android-arm,android-arm64`.

## On the phone

The first time it asks to show notifications and to run in the background (Android's battery saver would
otherwise pause it). *Alerts with the screen off* in the app shows what is missing, with a **Fix** button, and
**Test the siren** plays it for 3 seconds. The quiet "SOS is listening" notification can be hidden in Android's
settings (its channel) — alerts still come.
