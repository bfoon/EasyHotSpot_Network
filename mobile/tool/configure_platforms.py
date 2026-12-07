#!/usr/bin/env python3
"""Run once after `flutter create` (see README): internet, camera (QR), the VPN, plain-HTTP to the box
inside the tunnel, and the app name.  Safe to run again."""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
found = 0

man = ROOT / 'android/app/src/main/AndroidManifest.xml'
if man.exists():
    found += 1
    s = man.read_text()
    for p in ['INTERNET', 'ACCESS_NETWORK_STATE', 'CAMERA', 'FOREGROUND_SERVICE', 'POST_NOTIFICATIONS']:
        if f'android.permission.{p}"' not in s:
            s = re.sub(r'(<manifest[^>]*>\n)', lambda m: m.group(1) + f'    <uses-permission android:name="android.permission.{p}"/>\n', s, count=1)
    # the API runs on plain HTTP *inside* the encrypted tunnel (10.250.x.1)
    if 'usesCleartextTraffic' not in s:
        s = s.replace('<application', '<application android:usesCleartextTraffic="true"', 1)
    s = re.sub(r'android:label="[^"]*"', 'android:label="EasyHotSpot"', s, count=1)
    man.write_text(s)
    print('  Android manifest: permissions, cleartext inside the tunnel, label')
    for g in [ROOT / 'android/app/build.gradle.kts', ROOT / 'android/app/build.gradle']:
        if g.exists():
            t = g.read_text()
            t2 = re.sub(r'minSdk\s*=\s*flutter\.minSdkVersion', 'minSdk = 24', t)
            t2 = re.sub(r'minSdkVersion\s+flutter\.minSdkVersion', 'minSdkVersion 24', t2)
            if 'lint {' not in t2 and 'lintOptions' not in t2:      # Java 17 runners trip over AGP 9 release lint
                t2 = t2.replace('android {', 'android {\n    lint {\n        checkReleaseBuilds = false\n        abortOnError = false\n    }', 1)
            if t2 != t:
                g.write_text(t2)
                print(f'  {g.name}: minSdk 24, release lint off')

plist = ROOT / 'ios/Runner/Info.plist'
if plist.exists():
    found += 1
    s = plist.read_text()
    add = ''
    if 'NSCameraUsageDescription' not in s:
        add += '\t<key>NSCameraUsageDescription</key>\n\t<string>Scan the pairing code shown on your EasyHotSpot box.</string>\n'
    if 'NSAppTransportSecurity' not in s:
        add += ('\t<key>NSAppTransportSecurity</key>\n\t<dict>\n\t\t<key>NSAllowsArbitraryLoads</key>\n\t\t<true/>\n\t</dict>\n')
    if add:
        s = s.replace('<dict>\n', '<dict>\n' + add, 1)
        plist.write_text(s)
        print('  iOS Info.plist: camera, plain HTTP inside the tunnel')

if not found:
    sys.exit('Run `flutter create --org gm.easysolutions --project-name easyhotspot_app --platforms android,ios .` first')
