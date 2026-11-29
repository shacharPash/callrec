#!/usr/bin/env bash
# Builds CallRec.app (menu bar app) and a zip to share. Needs only the Xcode Command Line Tools.
# Signs it with the free self-signed certificate SIGN_IDENTITY from the login keychain (made once by
# app/create-signing-cert.sh): every build signed with it is the same app to macOS, so updates keep the
# Microphone and System Audio Recording permissions.
# SIGN_IDENTITY=- signs ad hoc instead, for a build to try out on this Mac (release.sh refuses it).
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"
OUT="$ROOT/build"
APP="$OUT/CallRec.app"
SIGN_IDENTITY="${SIGN_IDENTITY:-shacharPash Code Signing}"

die() { printf '\nError: %s\n' "$1" >&2; exit 1; }

if [ "$SIGN_IDENTITY" != "-" ]; then
  security find-certificate -c "$SIGN_IDENTITY" >/dev/null 2>&1 \
    || die "The signing certificate '$SIGN_IDENTITY' is not in the keychain. Create it once with app/create-signing-cert.sh, or set SIGN_IDENTITY=- for an ad hoc signed app to try out."
fi

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/engine"

echo "→ Compiling"
swiftc -O -swift-version 5 -parse-as-library -target arm64-apple-macos14.2 \
  CallRec.swift Library.swift Updater.swift -o "$APP/Contents/MacOS/CallRec"

echo "→ Icon"
ICONSET="$OUT/AppIcon.iconset"
rm -rf "$ICONSET" && mkdir -p "$ICONSET"
swift icon.swift "$OUT/icon.png" >/dev/null
for s in 16 32 128 256 512; do
  sips -z $s $s "$OUT/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$OUT/icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
rm -rf "$ICONSET" "$OUT/icon.png"

cp Info.plist "$APP/Contents/Info.plist"
cp "$ROOT/callrec" "$ROOT/setup.sh" "$APP/Contents/Resources/engine/"
chmod +x "$APP/Contents/Resources/engine/"*

if [ "$SIGN_IDENTITY" = "-" ]; then
  echo "→ Signing (ad hoc)"
else
  echo "→ Signing ($SIGN_IDENTITY)"
fi
codesign --force --deep --timestamp=none --sign "$SIGN_IDENTITY" "$APP"
codesign --verify --deep --strict "$APP" || die "The signature check failed."

ditto -c -k --keepParent "$APP" "$OUT/CallRec.zip"
echo "✔ $APP"
echo "✔ $OUT/CallRec.zip (to share)"
