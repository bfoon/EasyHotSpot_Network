#!/bin/sh
# Tries the file half of EHS Files on a computer. Needs a JDK, org.json (JSON=…/json.jar) and the SDK's android.jar (ANDROID_JAR).
cd "$(dirname "$0")/.." || exit 1; O=$(mktemp -d); CP="$JSON:$ANDROID_JAR"; J=java/gm/easysolutions/pocket
javac -nowarn -d "$O" -cp "$CP" $(find test/fake -name '*.java') test/Shelf.java $J/Disk.java $J/Give.java $J/Seal.java $J/Net.java && java -cp "$O:$CP" gm.easysolutions.pocket.Shelf; R=$?; rm -r "$O"; exit $R
