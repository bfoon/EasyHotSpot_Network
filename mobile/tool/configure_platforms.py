#!/usr/bin/env python3
"""Run once after `flutter create` (see README).  Safe to run again.

Android:
  * permissions: internet, camera (pairing QR), VPN service, notifications, fingerprint / face unlock,
    photos & files (file server backup)
  * the EasyHotSpot logo: launcher icon (adaptive + Android 13 themed), splash screen (old and Android 12+)
  * AppCompat themes + FlutterFragmentActivity (needed by the app lock's fingerprint dialog)
  * no cloud backup: the phone's WireGuard keys must never leave it, and restored Keystore data is unreadable
  * release signing from android/key.properties when present (CI writes it from repository secrets)
  * ProGuard rules so R8 keeps the WireGuard and ML Kit (QR) classes in release builds
iOS: app icon, launch screen, camera / photos / Face ID texts, plain HTTP inside the tunnel.
"""
import json
import pathlib
import re
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
BRAND = ROOT / 'branding'
found = 0


def say(msg):
    print('  ' + msg)


# ───────────────────────────────────────────── Android
man = ROOT / 'android/app/src/main/AndroidManifest.xml'
if man.exists():
    found += 1
    s = man.read_text()
    for p in ['INTERNET', 'ACCESS_NETWORK_STATE', 'CAMERA', 'FOREGROUND_SERVICE', 'POST_NOTIFICATIONS',
              'USE_BIOMETRIC', 'VIBRATE', 'ACCESS_FINE_LOCATION', 'ACCESS_COARSE_LOCATION',
              # File server: back up photos (originals, with the place they were taken) and any folder
              'READ_MEDIA_IMAGES', 'READ_MEDIA_VIDEO', 'READ_MEDIA_VISUAL_USER_SELECTED', 'ACCESS_MEDIA_LOCATION',
              'READ_EXTERNAL_STORAGE', 'MANAGE_EXTERNAL_STORAGE', 'ACCESS_WIFI_STATE',
              # Calls tab (EHS Talk): the microphone, speaker / earpiece, Bluetooth headsets, awake during a call
              'RECORD_AUDIO', 'MODIFY_AUDIO_SETTINGS', 'BLUETOOTH', 'BLUETOOTH_CONNECT', 'WAKE_LOCK']:
        if f'android.permission.{p}"' not in s:
            s = re.sub(r'(<manifest[^>]*>\s*\n)', lambda m: m.group(1) + f'    <uses-permission android:name="android.permission.{p}"/>\n', s, count=1)
    # the phone works without a camera (paste / photo), so don't hide the app from such devices
    if 'android.hardware.camera"' not in s:
        s = re.sub(r'(<manifest[^>]*>\s*\n)', lambda m: m.group(1) + '    <uses-feature android:name="android.hardware.camera" android:required="false"/>\n', s, count=1)

    def app_attr(text, name, value):
        if f'android:{name}=' in text:
            return re.sub(rf'android:{name}="[^"]*"', f'android:{name}="{value}"', text, count=1)
        return text.replace('<application', f'<application android:{name}="{value}"', 1)

    s = app_attr(s, 'label', 'EasyHotSpot')
    s = app_attr(s, 'icon', '@mipmap/ic_launcher')
    s = app_attr(s, 'roundIcon', '@mipmap/ic_launcher_round')
    s = app_attr(s, 'usesCleartextTraffic', 'true')   # the API is plain HTTP *inside* the encrypted tunnel (10.250.x.1)
    s = app_attr(s, 'allowBackup', 'false')
    s = app_attr(s, 'requestLegacyExternalStorage', 'true')   # Android 10: read folders to back them up
    man.write_text(s)
    say('Android manifest: permissions, label, icon, cleartext inside the tunnel, no cloud backup')

    # the logo, splash and themes
    res_src = BRAND / 'android/res'
    res_dst = ROOT / 'android/app/src/main/res'
    if res_src.exists():
        n = 0
        for f in res_src.rglob('*'):
            if f.is_file():
                d = res_dst / f.relative_to(res_src)
                d.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, d)
                n += 1
        say(f'Android logo, splash and themes: {n} files')

    # FlutterFragmentActivity — the fingerprint / face unlock dialog needs a FragmentActivity
    for main in list((ROOT / 'android/app/src/main').rglob('MainActivity.kt')) + list((ROOT / 'android/app/src/main').rglob('MainActivity.java')):
        t = main.read_text()
        t2 = re.sub(r'\bFlutterActivity\b', 'FlutterFragmentActivity', t)
        if t2 != t:
            main.write_text(t2)
            say(f'{main.name}: FlutterFragmentActivity')

    # ProGuard / R8: keep the WireGuard backend (JNI) and ML Kit (QR) in release builds
    (ROOT / 'android/app/proguard-rules.pro').write_text(
        '# EasyHotSpot — written by tool/configure_platforms.py\n'
        '-keep class com.wireguard.** { *; }\n-dontwarn com.wireguard.**\n'
        '-keep class com.google.mlkit.** { *; }\n-dontwarn com.google.mlkit.**\n'
        '-keep class com.google.android.gms.internal.mlkit_vision_barcode.** { *; }\n'
        '-dontwarn com.google.android.play.core.**\n')
    say('proguard-rules.pro: WireGuard and ML Kit kept')

    for g in [ROOT / 'android/app/build.gradle.kts', ROOT / 'android/app/build.gradle']:
        if not g.exists():
            continue
        kts = g.suffix == '.kts'
        t = g.read_text()
        t2 = re.sub(r'minSdk\s*=\s*flutter\.minSdkVersion', 'minSdk = 24', t)
        t2 = re.sub(r'minSdkVersion\s+flutter\.minSdkVersion', 'minSdkVersion 24', t2)
        if 'lint {' not in t2 and 'lintOptions' not in t2:      # Java 17 runners trip over AGP 9 release lint
            t2 = t2.replace('android {', 'android {\n    lint {\n        checkReleaseBuilds = false\n        abortOnError = false\n    }', 1)
        # release signing: android/key.properties (storeFile, storePassword, keyAlias, keyPassword)
        if 'ehsKeys' not in t2:
            if kts:
                # plain Kotlin: in a Gradle script `java` means the Java extension, so java.util.* doesn't resolve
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
        # AppCompat themes (values/styles.xml) need the AppCompat library in the app itself
        if 'androidx.appcompat:appcompat' not in t2:
            dep = 'implementation("androidx.appcompat:appcompat:1.7.0")' if kts else "implementation 'androidx.appcompat:appcompat:1.7.0'"
            t2 = t2.rstrip() + f'\n\ndependencies {{\n    {dep}\n}}\n'
        if t2 != t:
            g.write_text(t2)
            say(f'{g.name}: minSdk 24, release lint off, release signing, AppCompat')

# ───────────────────────────────────────────── iOS
ios = ROOT / 'ios/Runner'
plist = ios / 'Info.plist'
if plist.exists():
    found += 1
    s = plist.read_text()
    add = ''
    texts = {
        'NSCameraUsageDescription': 'Scan the pairing code shown on your EasyHotSpot box.',
        'NSPhotoLibraryUsageDescription': 'Back up your photos to your own server, send them in chat, and read a pairing code from a screenshot.',
        'NSPhotoLibraryAddUsageDescription': 'Save photos from your server to the phone.',
        'NSFaceIDUsageDescription': 'Unlock the EasyHotSpot app.',
        'NSLocationWhenInUseUsageDescription': 'Put a hosted printer on the map where you are standing.',
    }
    for k, v in texts.items():
        if k not in s:
            add += f'\t<key>{k}</key>\n\t<string>{v}</string>\n'
    if 'NSAppTransportSecurity' not in s:
        add += '\t<key>NSAppTransportSecurity</key>\n\t<dict>\n\t\t<key>NSAllowsArbitraryLoads</key>\n\t\t<true/>\n\t</dict>\n'
    s = re.sub(r'(<key>CFBundleDisplayName</key>\s*<string>)[^<]*', r'\1EasyHotSpot', s)
    if add:
        s = s.replace('<dict>\n', '<dict>\n' + add, 1)
    plist.write_text(s)
    say('iOS Info.plist: camera, photos, Face ID, plain HTTP inside the tunnel, name')

    icons = ios / 'Assets.xcassets/AppIcon.appiconset'
    cj = icons / 'Contents.json'
    if cj.exists():
        data = json.loads(cj.read_text())
        n = 0
        for img in data.get('images', []):
            fn, size, scale = img.get('filename'), img.get('size', ''), img.get('scale', '1x')
            if not fn or 'x' not in size:
                continue
            px = round(float(size.split('x')[0]) * int(scale.rstrip('x')))
            src = BRAND / f'ios/AppIcon/Icon-{px}.png'
            if src.exists():
                shutil.copyfile(src, icons / fn)
                n += 1
        say(f'iOS app icon: {n} sizes')
    launch = ios / 'Assets.xcassets/LaunchImage.imageset'
    if launch.exists():
        for f in (BRAND / 'ios/LaunchImage').glob('*.png'):
            shutil.copyfile(f, launch / f.name)
        sb = ios / 'Base.lproj/LaunchScreen.storyboard'
        if sb.exists():
            t = sb.read_text()
            t = re.sub(r'<color key="backgroundColor"[^>]*/>',
                       '<color key="backgroundColor" red="0.043" green="0.478" blue="0.294" alpha="1" colorSpace="custom" customColorSpace="sRGB"/>', t)
            sb.write_text(t)
        say('iOS launch screen: brand green with the logo')

if not found:
    sys.exit('Run `flutter create --org gm.easysolutions --project-name easyhotspot_app --platforms android,ios .` first')
