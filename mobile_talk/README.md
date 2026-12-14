# EHS Talk (Flutter) — the customers' calling and messaging app

Free calls, messages, voice notes and pictures between people on an EasyHotSpot Wi-Fi, through the box (module
**Calls & messaging**). The same screens are the **Calls** tab of the EHS app (`mobile/`): both use the shared
package `mobile/packages/ehs_talk`.

- **Finds the box by itself** on its Wi-Fi (the hotspot's own name for the box), or the address on the poster.
- **Signs in** with a voucher code, a member login, or as a visitor (when the box allows it).
- **Chats** with ✓ / ✓✓ read ticks, **voice notes** (hold the microphone), pictures and files; **Support** pinned.
- **Calls** through the box's call server (SIP over WebSocket, WebRTC voice): ringing screen, mute, speaker,
  keypad; unanswered calls offer a voice note. Dial 100 for support, 600 to test the sound, site code + number for
  a partner site.

## Build

On GitHub: push the repository — **Actions → EHS Talk app** builds the APK (Artifacts). Upload it on the box:
**Calls & messaging → Calls overview → Upload app**; customers then download it from `/talk/app.apk`.

On your computer, with Flutter 3.24 or newer and Java 21:

```bash
cd mobile_talk
flutter create --org gm.easysolutions --project-name ehs_talk_app --platforms android .
python3 tool/configure_platforms.py
flutter pub get
python3 tool/fix_plugins.py               # raises old plugins' compileSdk (safety net)
flutter run
```

The phone must have the app open (or in the background, not closed) to ring: push notifications for calls need a
cloud service, which the box does not use — everything stays on your Wi-Fi.
