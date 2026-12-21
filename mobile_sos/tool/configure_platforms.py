#!/usr/bin/env python3
"""Run once after `flutter create` (the workflow does). Safe to run again.

Android:
  * permissions the app asks for: microphone (voice notes), location (where help is needed); the guard plugin
    (plugins/ehs_sos_guard) brings its own: notifications, the background service, boot, vibration, wake lock;
  * plain HTTP to the box on its own Wi-Fi (the box has no public certificate);
  * the app opens over the lock screen when an alert asks for it (showWhenLocked, turnScreenOn);
  * minSdk 24 (Android 7.0: the voice-note recorder needs it), release lint off, release signing from
    android/key.properties when CI wrote it from the repository secrets;
  * the red SOS launcher icon from branding/.
"""
import pathlib
import re
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent
man = ROOT / "android/app/src/main/AndroidManifest.xml"
if not man.exists():
    raise SystemExit("No android/ folder: run `flutter create --platforms android .` first")

s = man.read_text()
for p in ["INTERNET", "ACCESS_NETWORK_STATE", "ACCESS_WIFI_STATE", "RECORD_AUDIO", "ACCESS_FINE_LOCATION",
          "ACCESS_COARSE_LOCATION", "VIBRATE", "WAKE_LOCK", "POST_NOTIFICATIONS"]:
    if f'android.permission.{p}"' not in s:
        s = re.sub(r"(<manifest[^>]*>\s*\n)", lambda m: m.group(1) + f'    <uses-permission android:name="android.permission.{p}"/>\n',
                   s, count=1)
if "usesCleartextTraffic" not in s:
    s = s.replace("<application", '<application android:usesCleartextTraffic="true"', 1)
s = re.sub(r'android:label="[^"]*"', 'android:label="EHS SOS"', s, count=1)
# an alert's full-screen notification opens the app on top of the lock screen and wakes the screen
if "showWhenLocked" not in s:
    s = re.sub(r'(<activity\b[^>]*android:name="\.MainActivity")',
               r'\1\n            android:showWhenLocked="true"\n            android:turnScreenOn="true"', s, count=1)
man.write_text(s)
print("  Android: permissions, plain HTTP to the box, over the lock screen, app name")

for g in [ROOT / "android/app/build.gradle.kts", ROOT / "android/app/build.gradle"]:
    if not g.exists():
        continue
    kts = g.suffix == ".kts"
    t = g.read_text()
    t2 = re.sub(r"minSdk\s*=\s*(flutter\.minSdkVersion|2[0-3]\b|1\d\b)", "minSdk = 24", t)
    t2 = re.sub(r"minSdkVersion\s+(flutter\.minSdkVersion|2[0-3]\b|1\d\b)", "minSdkVersion 24", t2)
    if "lint {" not in t2 and "lintOptions" not in t2:
        t2 = t2.replace("android {", "android {\n    lint {\n        checkReleaseBuilds = false\n        abortOnError = false\n    }", 1)
    if "ehsKeys" not in t2:                         # release signing: android/key.properties (see the workflow)
        if kts:
            head = ('// release signing: android/key.properties (written by CI from repository secrets)\n'
                    'val ehsKeys: Map<String, String> = rootProject.file("key.properties").let { f ->\n'
                    '    if (!f.exists()) emptyMap() else f.readLines()\n'
                    '        .map { it.trim() }\n'
                    '        .filter { it.isNotEmpty() && !it.startsWith("#") && it.contains("=") }\n'
                    '        .associate { it.substringBefore("=").trim() to it.substringAfter("=").trim() }\n'
                    '}\n\n')
            block = ('    signingConfigs {\n        create("release") {\n'
                     '            if (ehsKeys.isNotEmpty()) {\n'
                     '                storeFile = file(ehsKeys.getValue("storeFile"))\n'
                     '                storePassword = ehsKeys.getValue("storePassword")\n'
                     '                keyAlias = ehsKeys.getValue("keyAlias")\n'
                     '                keyPassword = ehsKeys.getValue("keyPassword")\n'
                     '            }\n        }\n    }\n')
            use = 'signingConfig = if (ehsKeys.isEmpty()) signingConfigs.getByName("debug") else signingConfigs.getByName("release")'
            t2 = re.sub(r'signingConfig\s*=\s*signingConfigs\.getByName\("debug"\)', use, t2)
        else:
            head = ("def ehsKeys = new Properties()\n"
                    "def ehsKeyFile = rootProject.file('key.properties')\n"
                    "if (ehsKeyFile.exists()) { ehsKeyFile.withInputStream { ehsKeys.load(it) } }\n\n")
            block = ("    signingConfigs {\n        release {\n"
                     "            if (!ehsKeys.isEmpty()) {\n"
                     "                storeFile file(ehsKeys['storeFile'])\n"
                     "                storePassword ehsKeys['storePassword']\n"
                     "                keyAlias ehsKeys['keyAlias']\n"
                     "                keyPassword ehsKeys['keyPassword']\n"
                     "            }\n        }\n    }\n")
            use = 'signingConfig ehsKeys.isEmpty() ? signingConfigs.debug : signingConfigs.release'
            t2 = re.sub(r'signingConfig\s*=?\s*signingConfigs\.debug', use, t2)
        t2 = re.sub(r'^android \{', head + 'android {', t2, count=1, flags=re.M)
        t2 = re.sub(r'^(\s*)buildTypes \{', lambda m: block + m.group(0), t2, count=1, flags=re.M)
    if t2 != t:
        g.write_text(t2)
        print(f"  {g.name}: minSdk 24, release lint off, release signing")

brand = ROOT / "branding/android/res"
res = ROOT / "android/app/src/main/res"
if brand.exists() and res.exists():
    for f in brand.rglob("*.png"):
        dest = res / f.relative_to(brand)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
    for xml in res.glob("mipmap-anydpi*/ic_launcher*.xml"):   # an adaptive icon would hide the SOS picture
        xml.unlink()
    print("  launcher icon: SOS")
