#!/usr/bin/env bash
# Makes the EasyHotSpot Android release key ONCE and prints the 4 GitHub secrets for it.
#
#   bash mobile/tool/make_keystore.sh
#
# Then on GitHub: Settings → Secrets and variables → Actions → New repository secret, for each of
#   ANDROID_KEYSTORE_BASE64, ANDROID_KEYSTORE_PASSWORD, ANDROID_KEY_ALIAS, ANDROID_KEY_PASSWORD
#
# KEEP easyhotspot-release.jks AND ITS PASSWORD SAFE (offline backup).  Every update must be signed with
# this same key — if it is lost, phones have to uninstall the app (and pair again) to install a new one.
# Needs `keytool` (comes with Java / Android Studio).
set -euo pipefail
OUT="${1:-easyhotspot-release.jks}"
ALIAS=easyhotspot
command -v keytool >/dev/null || { echo "keytool not found: install Java 17+ (or use Android Studio's jbr/bin/keytool)"; exit 1; }
[ -e "$OUT" ] && { echo "$OUT already exists — not overwriting your key."; exit 1; }
PASS=$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-28)
keytool -genkeypair -v -keystore "$OUT" -storetype PKCS12 -alias "$ALIAS" -keyalg RSA -keysize 4096 \
  -validity 10000 -storepass "$PASS" -keypass "$PASS" \
  -dname "CN=EasyHotSpot, O=Easy Solutions, L=Banjul, C=GM" >/dev/null
B64=$(base64 < "$OUT" | tr -d '\n')
cat <<MSG

Release key: $OUT  (back it up with the password below)

Add these GitHub repository secrets:

  ANDROID_KEYSTORE_BASE64   = (the long text in ${OUT}.base64.txt)
  ANDROID_KEYSTORE_PASSWORD = $PASS
  ANDROID_KEY_ALIAS         = $ALIAS
  ANDROID_KEY_PASSWORD      = $PASS

MSG
printf '%s' "$B64" > "${OUT}.base64.txt"
echo "Delete ${OUT}.base64.txt once the secret is saved."
