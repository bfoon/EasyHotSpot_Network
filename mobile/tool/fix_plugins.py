#!/usr/bin/env python3
"""Run after `flutter pub get`: raise old plugins' compileSdk so the release build passes.

Some plugins (wireguard_flutter 0.1.x) still compile against Android 31, while the AndroidX libraries
they pull in need 33-34, so Gradle stops in `:<plugin>:checkReleaseAarMetadata`.  Only compileSdk
changes (the SDK the plugin is compiled against) — not minSdk / targetSdk, so phones and behaviour
are unaffected.  Safe to run again.
"""
import json
import os
import pathlib
import re
import sys

WANT = int(os.environ.get("EHS_COMPILE_SDK", "36"))
ROOT = pathlib.Path(__file__).resolve().parent.parent
cfg = ROOT / ".dart_tool" / "package_config.json"
if not cfg.exists():
    sys.exit("run `flutter pub get` first")

PAT = re.compile(r"(compileSdk(?:Version)?\s*(?:=\s*)?)(\d+)")
changed = 0
for pkg in json.loads(cfg.read_text())["packages"]:
    uri = pkg.get("rootUri", "")
    if not uri.startswith("file://"):
        continue
    android = pathlib.Path(uri[7:]) / "android"
    for name in ("build.gradle", "build.gradle.kts"):
        f = android / name
        if not f.exists():
            continue
        text = f.read_text()

        def bump(m):
            return m.group(1) + str(WANT) if int(m.group(2)) < WANT else m.group(0)
        new = PAT.sub(bump, text)
        if new != text:
            f.write_text(new)
            changed += 1
            print(f"  {pkg['name']}: compileSdk → {WANT} ({f})")
print(f"  {changed} plugin(s) adjusted")
