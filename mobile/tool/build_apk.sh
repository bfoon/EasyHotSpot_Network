#!/usr/bin/env bash
# Builds the release APK on GitHub (both apps: mobile/ and mobile_talk/), with retries that fit the failure:
#   * a download server refused (429 Too Many Requests, a dropped connection): wait 1, 2, 3 minutes and build
#     again — what arrived is kept in ~/.gradle, so every try fetches less;
#   * Google's Maven mirror itself unreachable: once more without the mirror script;
#   * anything else (a compile error, a missing plugin…): stop at once — retrying the same mistake only wastes
#     minutes and, worse, sent the build to Maven Central without the mirror, where it then failed with 429s.
# Usage (in the app folder):  bash <path>/build_apk.sh <flutter build apk arguments…>
set -u
NET='429|Too Many Requests|Could not (GET|HEAD) |Could not get resource|Connection reset|Read timed out|Connect timed out|error while downloading artifacts from the network|Remote host terminated the handshake'
MIRROR_DOWN="Could not (GET|HEAD) 'https://maven-central\.storage-download\.googleapis\.com[^']*'\. Received status code 5|Could not (GET|HEAD) 'https://maven-central\.storage-download\.googleapis\.com[^']*'\.$"
TRIES=4
for i in $(seq 1 $TRIES); do
  flutter build apk "$@" 2>&1 | tee build.log
  [ "${PIPESTATUS[0]}" = 0 ] && exit 0
  if [ -f ~/.gradle/init.d/maven-mirror.gradle ] && grep -qE "$MIRROR_DOWN" build.log && ! grep -q "429" build.log; then
    echo "::warning::Google's Maven mirror did not answer — trying once without it"
    rm -f ~/.gradle/init.d/maven-mirror.gradle
    continue
  fi
  if ! grep -qE "$NET" build.log; then
    echo "::error::The build failed, and not because of a download server — see the error above (no retry)."
    exit 1
  fi
  if [ "$i" -lt "$TRIES" ]; then
    echo "::warning::a download server refused (attempt $i of $TRIES) — waiting $((i * 60)) s before trying again"
    sleep $((i * 60))
  fi
done
echo "::error::Download servers kept refusing after $TRIES tries. Run the workflow again in a few minutes."
exit 1
