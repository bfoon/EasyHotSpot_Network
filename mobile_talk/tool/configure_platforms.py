#!/usr/bin/env python3
"""Run once after `flutter create` (see README).  Safe to run again.

Android: microphone, audio routing, Bluetooth headsets, notifications, staying awake during a call; plain HTTP to
the box on its own Wi-Fi (the box makes its own certificate); minSdk 24 = Android 7.0 (the voice-note recorder,
record 7, needs 24; it is also Flutter's own default); the EasyHotSpot logo from ../mobile/branding when present."""
import pathlib
import re
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent
man = ROOT / "android/app/src/main/AndroidManifest.xml"
if not man.exists():
    raise SystemExit("No android/ folder: run `flutter create --platforms android .` first")
s = man.read_text()
for p in ["INTERNET", "ACCESS_NETWORK_STATE", "ACCESS_WIFI_STATE", "RECORD_AUDIO", "MODIFY_AUDIO_SETTINGS",
          "BLUETOOTH", "BLUETOOTH_CONNECT", "WAKE_LOCK", "VIBRATE", "POST_NOTIFICATIONS", "CHANGE_NETWORK_STATE"]:
    if f'android.permission.{p}"' not in s:
        s = re.sub(r"(<manifest[^>]*>\s*\n)", lambda m: m.group(1) + f'    <uses-permission android:name="android.permission.{p}"/>\n',
                   s, count=1)
if "usesCleartextTraffic" not in s:
    s = s.replace("<application", '<application android:usesCleartextTraffic="true"', 1)
s = re.sub(r'android:label="[^"]*"', 'android:label="EHS Talk"', s, count=1)
man.write_text(s)
print("  Android permissions, plain HTTP to the box, app name")

for name in ("build.gradle.kts", "build.gradle"):
    g = ROOT / "android/app" / name
    if g.exists():
        t = g.read_text()
        # 24, never lower: the recorder's Android library declares minSdk 24, so 23 stops the build at
        # "Manifest merger failed".  An android/ folder made by an older run (minSdk = 23) is raised too.
        t = re.sub(r"minSdk\s*=\s*(flutter\.minSdkVersion|2[0-3]\b|1\d\b)", "minSdk = 24", t)
        t = re.sub(r"minSdkVersion\s+(flutter\.minSdkVersion|2[0-3]\b|1\d\b)", "minSdkVersion 24", t)
        g.write_text(t)
        print(f"  {name}: minSdk 24")

brand = ROOT.parent / "mobile/branding/android/res"
res = ROOT / "android/app/src/main/res"
if brand.exists() and res.exists():
    for f in brand.rglob("*.png"):
        if "launcher" in f.name or "ic_launcher" in f.name:
            dest = res / f.relative_to(brand)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
    print("  launcher icon")
