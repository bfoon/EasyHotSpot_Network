#!/bin/sh
# Tries on a computer: the file half of EHS Files, and the gate of EasyProtect. Needs a JDK, org.json (JSON=…/json.jar) and the SDK's android.jar (ANDROID_JAR).
cd "$(dirname "$0")/.." || exit 1; O=$(mktemp -d); CP="$JSON:$ANDROID_JAR"; J=java/gm/easysolutions/pocket; R=0
javac -nowarn -d "$O" -cp "$CP" $(find test/fake -name '*.java') test/Shelf.java test/Gate.java $J/Disk.java $J/Give.java $J/Seal.java $J/Net.java $J/Names.java $J/Cloak.java || R=1
java -cp "$O:$CP" gm.easysolutions.pocket.Shelf || R=1; java -cp "$O:$CP" gm.easysolutions.pocket.Gate $LIST || R=1; rm -r "$O"; exit $R
