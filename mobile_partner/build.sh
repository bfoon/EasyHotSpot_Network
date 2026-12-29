#!/bin/sh
# Builds apps/fvouchers/app/partner.apk: the partner app without a partner and without a signature. The box adds both when
# somebody downloads it (apps/fvouchers/apk.py). Needed only after changing static/partner/ or this folder:
#   sudo apt-get install -y openjdk-21-jdk-headless aapt dalvik-exchange libandroid-23-java
#   mobile_partner/build.sh
set -e
cd "$(dirname "$0")"
SDK=${ANDROID_JAR:-/usr/lib/android-sdk/platforms/android-23/android.jar}
[ -f "$SDK" ] || SDK=/usr/share/java/com.android.android-23.jar
DX=$(command -v dx || command -v dalvik-exchange)
B=$(mktemp -d); trap 'rm -rf "$B"' EXIT
mkdir -p "$B/assets/www" "$B/classes" "$B/gen"
cp ../static/partner/index.html ../static/partner/app.js ../static/partner/app.css ../static/partner/jsQR.js ../static/partner/icon.svg ../static/partner/manifest.webmanifest ../static/partner/LICENSE-jsQR.txt "$B/assets/www/"
aapt package -f -m -J "$B/gen" -M AndroidManifest.xml -S res -I "$SDK"
javac -nowarn -Xlint:-options -source 8 -target 8 -encoding UTF-8 -bootclasspath "$SDK" -classpath "$SDK" -d "$B/classes" $(find src "$B/gen" -name '*.java')
"$DX" --dex --min-sdk-version=24 --output="$B/classes.dex" "$B/classes"
aapt package -f -M AndroidManifest.xml -S res -A "$B/assets" -I "$SDK" -F "$B/partner.apk"
(cd "$B" && aapt add partner.apk classes.dex >/dev/null)
cp "$B/partner.apk" ../apps/fvouchers/app/partner.apk
ls -l ../apps/fvouchers/app/partner.apk
