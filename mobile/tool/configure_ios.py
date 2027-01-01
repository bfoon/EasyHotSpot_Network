#!/usr/bin/env python3
"""After `flutter create --platforms ios` in an app folder: its name, its icon, what it asks for, and plain HTTP to the box on its own Wi-Fi.

    python3 ../mobile/tool/configure_ios.py "EHS SOS" icon.png          (run inside mobile_sos or mobile_talk, on a Mac)"""
import json
import plistlib
import re
import subprocess
import sys
from pathlib import Path

name, icon = sys.argv[1], Path(sys.argv[2])
run = Path("ios/Runner")
p = run / "Info.plist"
d = plistlib.loads(p.read_bytes())
d.update({"CFBundleDisplayName": name, "NSAppTransportSecurity": {"NSAllowsArbitraryLoads": True}, "ITSAppUsesNonExemptEncryption": False,
          "NSMicrophoneUsageDescription": "To talk, and to send voice notes.", "NSCameraUsageDescription": "To send a picture.", "NSPhotoLibraryUsageDescription": "To send a picture.",
          "NSLocationWhenInUseUsageDescription": "To tell your neighbours where help is needed.", "NSLocalNetworkUsageDescription": "To find the EasyHotSpot box on this Wi-Fi.",
          "UIBackgroundModes": ["audio", "voip"] if "Talk" in name else ["audio"]})
p.write_bytes(plistlib.dumps(d))
icons = run / "Assets.xcassets/AppIcon.appiconset"
for i in json.loads((icons / "Contents.json").read_text())["images"]:
    if i.get("filename"):
        px = round(float(i["size"].split("x")[0]) * int(i["scale"].rstrip("x")))
        # through JPEG: Apple refuses an icon that can be seen through
        subprocess.run(["sips", "-s", "format", "jpeg", "-z", str(px), str(px), str(icon), "--out", "/tmp/icon.jpg"], check=True, capture_output=True)
        subprocess.run(["sips", "-s", "format", "png", "/tmp/icon.jpg", "--out", str(icons / i["filename"])], check=True, capture_output=True)
pod = Path("ios/Podfile")
if pod.exists():
    pod.write_text(re.sub(r"^#?\s*platform :ios.*$", "platform :ios, '15.0'", pod.read_text(), flags=re.M))
q = Path("ios/Runner.xcodeproj/project.pbxproj")
q.write_text(re.sub(r"IPHONEOS_DEPLOYMENT_TARGET = [\d.]+;", "IPHONEOS_DEPLOYMENT_TARGET = 15.0;", q.read_text()))
print(f"  iPhone: {name}, icon, permissions, plain HTTP to the box")
