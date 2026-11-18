#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."

build_dir="$PWD/data/macos"
archive="$build_dir/JobScout-mac.zip"
mkdir -p "$build_dir"
staging="$(mktemp -d "$build_dir/.build.XXXXXX")"
trap 'rm -rf -- "$staging"' EXIT
app="$staging/Job Scout.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp scripts/macos/Info.plist "$app/Contents/Info.plist"
MACOSX_DEPLOYMENT_TARGET=12.0 xcrun swiftc -O -module-cache-path "$build_dir/module-cache" \
  scripts/macos/JobScout.swift -o "$app/Contents/MacOS/JobScout"

iconset="$staging/JobScout.iconset"
mkdir "$iconset"
"$app/Contents/MacOS/JobScout" --write-icon "$staging/icon.png"
for size in 16 32 128 256 512; do
  sips -z "$size" "$size" "$staging/icon.png" --out "$iconset/icon_${size}x${size}.png" >/dev/null
  sips -z "$((size*2))" "$((size*2))" "$staging/icon.png" --out "$iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$iconset" -o "$app/Contents/Resources/JobScout.icns"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
ditto -c -k --keepParent "$app" "$staging/JobScout-mac.zip"
cp "$app/Contents/MacOS/JobScout" "$staging/job-scout-wake"
mv -f "$staging/job-scout-wake" "$build_dir/job-scout-wake"
mv -f "$staging/JobScout-mac.zip" "$archive"
printf '%s\n' "$archive"
