#!/usr/bin/env bash
# Bundle uosc (https://github.com/tomasklaen/uosc, LGPL-2.1-or-later — compatible with Nimbus's GPL-3.0-or-later)
# into desktop/src-tauri/mpv: scripts/uosc + fonts. Our own script-opts/uosc.conf is kept.
set -euo pipefail
VER="${UOSC_VERSION:-5.2.0}"
DEST="$(cd "$(dirname "$0")/.." && pwd)/desktop/src-tauri/mpv"
TMP="$(mktemp -d)"
curl -fsSL --retry 3 -o "$TMP/uosc.zip" "https://github.com/tomasklaen/uosc/releases/download/${VER}/uosc.zip"
(cd "$TMP" && unzip -q uosc.zip)
rm -rf "$DEST/scripts/uosc" "$DEST/fonts"
cp -R "$TMP/scripts/uosc" "$DEST/scripts/uosc"
cp -R "$TMP/fonts" "$DEST/fonts"
SHA=$(sha256sum "$TMP/uosc.zip" 2>/dev/null | cut -d' ' -f1 || shasum -a 256 "$TMP/uosc.zip" | cut -d' ' -f1)
echo "uosc ${VER} from github.com/tomasklaen/uosc releases, sha256 ${SHA}. Licence: LGPL-2.1-or-later." > "$DEST/scripts/uosc/NIMBUS-BUNDLED.txt"
rm -rf "$TMP"
test -f "$DEST/scripts/uosc/main.lua"
echo "bundled uosc ${VER} (${SHA})"
# Upscaling presets: the same shader set the Mac app ships (repo shaders/upscale, licences alongside).
SRC="$(cd "$(dirname "$0")/.." && pwd)/shaders/upscale"
if [ -f "$SRC/presets.json" ]; then
  find "$DEST/shaders" -mindepth 1 ! -name README.md -delete 2>/dev/null || true
  cp "$SRC"/*.glsl "$SRC"/*.hook "$SRC"/presets.json "$SRC"/LICENSE.* "$DEST/shaders/"
  echo "bundled upscaling shaders: $(ls "$DEST/shaders" | wc -l) files"
fi
