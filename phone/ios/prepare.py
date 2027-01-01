#!/usr/bin/env python3
"""Puts the screens and the icons where phone/ios/project.yml looks for them (phone/ios/made, not in git)."""
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import build  # noqa: E402 — the same list of screens as on Android

COLOR = {"chat": (238, 240, 246), "meet": (241, 244, 234), "photos": (12, 16, 15), "files": (243, 245, 240), "protect": (21, 17, 14)}
for app in build.APPS:
    to = HERE / "made" / app
    shutil.rmtree(to, ignore_errors=True)
    to.mkdir(parents=True)
    build.assets(app, to)
    cat = to / "Assets.xcassets"
    (cat / "AppIcon.appiconset").mkdir(parents=True)
    (cat / "Launch.colorset").mkdir()
    info = {"version": 1, "author": "xcode"}
    (cat / "Contents.json").write_text(json.dumps({"info": info}))
    shutil.copy(HERE / "icons" / f"{app}.png", cat / "AppIcon.appiconset" / "icon.png")
    (cat / "AppIcon.appiconset" / "Contents.json").write_text(json.dumps({"images": [{"filename": "icon.png", "idiom": "universal", "platform": "ios", "size": "1024x1024"}], "info": info}))
    r, g, b = (f"{x / 255:.3f}" for x in COLOR[app])
    (cat / "Launch.colorset" / "Contents.json").write_text(json.dumps({"colors": [{"idiom": "universal", "color": {"color-space": "srgb", "components": {"red": r, "green": g, "blue": b, "alpha": "1.000"}}}], "info": info}))
print("ready")
