#!/usr/bin/env python3
"""Makes the phone apps, EHS Chat, EHS Meeting Notes, EHS Photos, EHS Files and EasyProtect, as APK files.

    python3 phone/build.py                 → phone/out/EHS-Chat-….apk, EHS-Meeting-Notes-….apk, EHS-Photos-….apk, EHS-Files-….apk, EasyProtect-….apk, SHA256SUMS

There is no Gradle and nothing is downloaded: the apps are plain Java and the screens of static/pocket. It needs a JDK (17 or newer) and the
Android SDK (ANDROID_HOME) with platform 34 and build-tools; GitHub's Linux machines have both (.github/workflows/phone-apps.yml).

Signing: PHONE_KEYSTORE (file), PHONE_KEYSTORE_PASS, PHONE_KEY_ALIAS, PHONE_KEY_PASS. Without them a throw-away key is made in phone/out: such an
app installs, but the next one, signed with another key, asks for the old one to be removed first."""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "out"
APPS = {"chat": ("gm.easysolutions.ehschat", "EHS Chat"), "meet": ("gm.easysolutions.ehsmeet", "EHS Meeting Notes"), "photos": ("gm.easysolutions.ehsphotos", "EHS Photos"), "files": ("gm.easysolutions.ehsfiles", "EHS Files"), "protect": ("gm.easysolutions.easyprotect", "EasyProtect")}
VERSION = (HERE / "VERSION").read_text().strip()
MIN, TARGET = 26, 34


def run(*a, **k):
    r = subprocess.run([str(x) for x in a], capture_output=True, text=True, **k)
    if r.returncode:
        sys.exit(f"{Path(str(a[0])).name} failed:\n{r.stdout}\n{r.stderr}")
    return r.stdout


SDK = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or ""
JAR = os.environ.get("ANDROID_JAR") or str(Path(SDK, "platforms", f"android-{TARGET}", "android.jar"))
TOOLS = max((p for p in Path(SDK, "build-tools").glob("*") if re.fullmatch(r"[\d.]+", p.name)), key=lambda p: [int(x) for x in p.name.split(".")], default=None) if SDK else None


def tool(name):
    for ext in ("", ".exe", ".bat"):
        if TOOLS and Path(TOOLS, name + ext).exists():
            return str(Path(TOOLS, name + ext))
    return shutil.which(name)


def code():
    """1.2.3 → 10203, so a newer version always installs over an older one."""
    a, b, c = (int(x) for x in VERSION.split("."))
    return a * 10000 + b * 100 + c


def key():
    e = os.environ
    if e.get("PHONE_KEYSTORE"):
        return e["PHONE_KEYSTORE"], e["PHONE_KEYSTORE_PASS"], e.get("PHONE_KEY_ALIAS") or "easyhotspot", e.get("PHONE_KEY_PASS") or e["PHONE_KEYSTORE_PASS"]
    k = OUT / "throwaway.p12"
    if not k.exists():
        run("keytool", "-genkeypair", "-keystore", k, "-storetype", "PKCS12", "-storepass", "throwaway", "-alias", "throwaway", "-keyalg", "RSA", "-keysize", "3072", "-validity", "9000", "-dname", "CN=EasyHotSpot throw-away key")
    print("Signed with a throw-away key. See the top of phone/build.py.")
    return k, "throwaway", "throwaway", "throwaway"


MORE = {"files": ("paper.js",), "protect": ("links.js",), "chat": ("voice.js", "chat-cards.js", "chat-call.js", "chat-room.js"), "meet": ("voice.js", "meet-ears.js", "meet-pen.js", "meet-room.js")}      # loaded before the app itself


def assets(app, to):
    """The screens, exactly as the box serves them."""
    web = to / "web"
    web.mkdir(parents=True)
    src = ROOT / "static" / "pocket"
    for n in ("core.css", "core.js", f"{app}.css", f"{app}.js") + MORE.get(app, ()) + (("mic.js",) if app in ("chat", "meet") else ()):
        shutil.copy(src / n, web / n)
    if app == "files":
        (web / "pdfjs").mkdir()
        for n in ("pdf.min.js", "pdf.worker.min.js", "LICENSE"):
            shutil.copy(ROOT / "static" / "vendor" / "pdfjs" / n, web / "pdfjs" / n)
    for p in sorted(src.glob(f"{app}-art-*")):
        shutil.copy(p, web / p.name)
    page = (HERE / "index.html").read_text()
    for a, b in {"@APP@": app, "@NAME@": APPS[app][1], "@MORE@": "".join(f'<script src="{n}"></script>' for n in MORE.get(app, ()))}.items():
        page = page.replace(a, b)
    (web / "index.html").write_text(page)


def manifest(app):
    s = (HERE / "manifest.xml").read_text()
    s = re.sub(r"<!-- ([a-z ]+) -->(.*?)<!-- /\1 -->", lambda m: m[2] if app in m[1].split() else "", s, flags=re.S)
    return s.replace("@ID@", APPS[app][0])


def build(app, sign):
    w = OUT / "work" / app
    shutil.rmtree(w, ignore_errors=True)
    (w / "cls").mkdir(parents=True)
    (w / "gen").mkdir()
    (w / "manifest.xml").write_text(manifest(app))
    assets(app, w / "assets")
    for part in ("main", app):
        run(tool("aapt2"), "compile", "--dir", HERE / "res" / part, "-o", w / f"{part}.zip")
    run(tool("aapt2"), "link", "-o", w / "a.apk", "-I", JAR, "--manifest", w / "manifest.xml", "-A", w / "assets", "--java", w / "gen", "--custom-package", "gm.easysolutions.pocket", "--min-sdk-version", MIN, "--target-sdk-version", TARGET, "--version-code", code(), "--version-name", VERSION, "--auto-add-overlay", w / "main.zip", "-R", w / f"{app}.zip")
    java = sorted((HERE / "java").rglob("*.java")) + sorted((w / "gen").rglob("*.java"))
    run("javac", "-nowarn", "-Xlint:-options", "-encoding", "UTF-8", "-source", "8", "-target", "8", "-bootclasspath", JAR, "-d", w / "cls", *java)
    if tool("d8"):
        run(tool("d8"), "--release", "--min-api", MIN, "--lib", JAR, "--output", w, *sorted((w / "cls").rglob("*.class")))
    else:                       # Debian and Ubuntu have the older tool
        run(tool("dalvik-exchange"), "--dex", f"--min-sdk-version={MIN}", f"--output={w / 'classes.dex'}", w / "cls")
    with zipfile.ZipFile(w / "a.apk", "a", zipfile.ZIP_DEFLATED) as z:
        z.write(w / "classes.dex", "classes.dex")
    run(tool("zipalign"), "-f", "-p", "4", w / "a.apk", w / "b.apk")
    to = OUT / f"{APPS[app][1].replace(' ', '-')}-{VERSION}.apk"
    store, sp, alias, kp = sign
    run(tool("apksigner"), "sign", "--ks", store, "--ks-key-alias", alias, "--ks-pass", "env:KS", "--key-pass", "env:KP", "--min-sdk-version", MIN, "--v1-signing-enabled", "false", "--out", to, w / "b.apk", env={**os.environ, "KS": sp, "KP": kp})
    run(tool("apksigner"), "verify", "--min-sdk-version", MIN, to)
    Path(str(to) + ".idsig").unlink(missing_ok=True)
    print(f"{to.name}  {to.stat().st_size / 1e6:.1f} MB")
    return to


if __name__ == "__main__":
    if not Path(JAR).exists() or not tool("aapt2"):
        sys.exit("The Android SDK is not here. Set ANDROID_HOME to it.")
    OUT.mkdir(exist_ok=True)
    k = key()
    made = [build(a, k) for a in APPS]
    (OUT / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in made))
